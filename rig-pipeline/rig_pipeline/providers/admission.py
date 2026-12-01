"""Shared task-admission backoff; an immutable task key survives every retry."""

from __future__ import annotations
from contextlib import contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import random
import time
import uuid
import httpx
from .client import AtlasError, SCHEMA_URL, read, save, utc_now, public_service_error


def retry_after_seconds(value, *, now=None):
    if value is None:
        return None
    try:
        seconds = float(value)
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except (TypeError, ValueError):
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return max(0.0, date.timestamp() - (time.time() if now is None else now))
        except (TypeError, ValueError, OverflowError):
            return None


def _wait(client, seconds, deadline):
    client.check_cancelled()
    if time.monotonic() + seconds >= deadline:
        raise AtlasError("World Labs admission is still delayed. Retry this job later to resume its saved request.")
    remaining = seconds
    while remaining > 0:
        interval = min(30.0, remaining)
        event = getattr(client, "cancel_event", None)
        if event is not None:
            event.wait(interval)
        else:
            time.sleep(interval)
        client.check_cancelled()
        remaining -= interval


@contextmanager
def _gate(client, root, deadline, metrics=None):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    stream = (root / "submissions.lock").open("a")
    os.chmod(root / "submissions.lock", 0o600)
    acquired = False
    started = time.monotonic()
    try:
        while True:
            client.check_cancelled()
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                _wait(client, 0.2, deadline)
        if metrics is not None:
            metrics["lock_wait_seconds"] += time.monotonic() - started
        yield root / "state.json"
    finally:
        if not acquired and metrics is not None:
            metrics["lock_wait_seconds"] += time.monotonic() - started
        if acquired:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def _endpoint(client, task):
    path = "/api/v2/tasks:" + task
    origin = SCHEMA_URL.split("/api/")[0]
    servers = client.schema.get("servers")
    if servers:
        origin = servers[0]["url"].rstrip("/")
    if origin != "https://api.atlas.worldlabs.ai" or path not in client.schema["paths"]:
        raise AtlasError("Atlas submission endpoint differs from the official schema.")
    if client.schema["components"]["securitySchemes"]["ApiKeyAuth"] != {
        "in": "header",
        "name": "WLT-Api-Key",
        "type": "apiKey",
    }:
        raise AtlasError("Atlas authentication schema is unsupported.")
    return origin + path


def _code(body):
    code = body.get("code") if isinstance(body, dict) else None
    return (
        code
        if isinstance(code, str) and code.isascii() and code.replace("_", "").isalnum() and len(code) < 80
        else "UNCLASSIFIED"
    )


def _task_concurrency(response, body, task):
    """Narrow only an explicitly named per-task limit; unknown limits stay global."""
    return (
        response.status_code == 429
        and _code(body) == "CONCURRENCY_LIMIT_EXCEEDED"
        and body.get("detail") == f"too many open {task} submissions for this account"
    )


def _pending(state, task):
    global_limit = {
        "until": float(state.get("next_allowed_epoch", 0)),
        "scope": "account",
        "reason": state.get("reason", "legacy"),
        "source_task": state.get("source_task"),
    }
    task_limit = state.get("task_cooldowns", {}).get(task, {})
    task_limit = {
        "until": float(task_limit.get("until", 0)),
        "scope": "task",
        "reason": task_limit.get("reason"),
        "source_task": task,
    }
    limit = max((global_limit, task_limit), key=lambda item: item["until"])
    return max(0.0, limit["until"] - time.time()), limit


def _update_state(state, task, delay, reason, *, task_scoped=False):
    """Keep independent cooldowns through unrelated successes and errors."""
    state = dict(state)
    state.update(version=2, updated_utc=utc_now())
    until = time.time() + delay
    if task_scoped:
        limits = dict(state.get("task_cooldowns", {}))
        if until > float(limits.get(task, {}).get("until", 0)):
            limits[task] = {"until": until, "reason": reason}
        state["task_cooldowns"] = limits
        # Keep the original inter-submission spacing even on scoped rejection.
        state = _update_state(state, task, 1.0, "submission_spacing")
    elif until > float(state.get("next_allowed_epoch", 0)):
        state.update(next_allowed_epoch=until, reason=reason, source_task=task)
    return state


def _save_audit(path, audit, session_id, operation_path):
    """Merge concurrent resumes without replacing another caller's receipts."""
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read(path) if path.exists() else {}
        merged = {**current, **audit}
        for name, identifier in [("attempts", "event_id"), ("sessions", "session_id")]:
            rows = {}
            for row in current.get(name, []):
                identity = row.get(identifier) or json.dumps(row, sort_keys=True)
                rows[identity] = row
            for row in audit.get(name, []):
                identity = row.get(identifier) or json.dumps(row, sort_keys=True)
                # Only this caller can update its live session. Historical
                # snapshots must not erase another caller's final timings.
                if identity not in rows or (name == "sessions" and identity == session_id):
                    rows[identity] = row
            merged[name] = list(rows.values())
        if current.get("started_utc"):
            merged["started_utc"] = min(current["started_utc"], audit["started_utc"])
        if operation_path.exists():
            operation = read(operation_path)
            timing_path = operation_path.with_name("timing.json")
            timing = read(timing_path) if timing_path.exists() else {}
            merged.update(
                status="accepted",
                operation_id=operation["id"],
                accepted_utc=current.get("accepted_utc")
                or timing.get("accepted_utc")
                or audit.get("accepted_utc")
                or utc_now(),
            )
        save(path, merged)


def submit_saved(
    client, task, request, stage, intent, *, transport=None, max_seconds=None, max_attempts=None, gate_dir=None
):
    """Submit an existing intent, or recover its operation; never make a new key."""
    directory = client.directory / stage
    operation_path = directory / "operation.json"
    if operation_path.exists():
        return read(operation_path)
    maximum = (
        float(os.environ.get("RIG_ATLAS_SUBMIT_MAX_SECONDS", "1200")) if max_seconds is None else float(max_seconds)
    )
    attempts = int(os.environ.get("RIG_ATLAS_SUBMIT_MAX_ATTEMPTS", "8")) if max_attempts is None else int(max_attempts)
    if not 0 < maximum <= 3600 or not 1 <= attempts <= 32:
        raise AtlasError("Atlas admission retry limits are invalid.")
    gate_root = Path(
        gate_dir or os.environ.get("RIG_ATLAS_ADMISSION_DIR") or Path.home() / ".cache/rig/atlas-admission"
    )
    endpoint = _endpoint(client, task)
    key = client.environment.get("WLT_API_KEY")
    if not key:
        raise AtlasError("World Labs API access is not configured.")
    canonical = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    request_hash = hashlib.sha256(canonical).hexdigest()
    if intent["task"] != task or intent["request_sha256"] != request_hash:
        raise AtlasError("Atlas request differs from its saved submission intent.")
    audit_path = directory / "admission.json"
    audit = (
        read(audit_path)
        if audit_path.exists()
        else {
            "started_utc": utc_now(),
            "request_sha256": request_hash,
            "idempotency_key_sha256": hashlib.sha256(intent["idempotency_key"].encode()).hexdigest(),
            "attempts": [],
        }
    )
    deadline = time.monotonic() + maximum
    started = time.monotonic()
    metrics = {
        "session_id": uuid.uuid4().hex,
        "started_utc": utc_now(),
        "task": task,
        "lock_wait_seconds": 0.0,
        "cooldown_wait_seconds": 0.0,
        "http_seconds": 0.0,
        "cooldowns": [],
    }
    audit.setdefault("sessions", []).append(metrics)
    try:
        with httpx.Client(transport=transport, follow_redirects=False) as http:
            number = 0
            while number < attempts:
                client.check_cancelled()
                if read(directory / "submission.json") != intent or read(directory / "request.json") != request:
                    raise AtlasError("Atlas submission inputs changed while waiting for admission.")
                pause = 0.0
                with _gate(client, gate_root, deadline, metrics) as state_path:
                    if operation_path.exists():
                        return read(operation_path)
                    state = read(state_path) if state_path.exists() else {}
                    pause, limiting = _pending(state, task)
                    if pause <= 0:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise AtlasError(
                                "Atlas admission reached its time budget; the saved request remains resumable."
                            )
                        number += 1
                        event = {"event_id": uuid.uuid4().hex, "utc": utc_now(), "attempt_this_resume": number}
                        server_delay = None
                        task_scoped = False
                        try:
                            http_started = time.monotonic()
                            try:
                                response = http.post(
                                    endpoint,
                                    json=request,
                                    headers={"WLT-Api-Key": key, "Idempotency-Key": intent["idempotency_key"]},
                                    timeout=httpx.Timeout(min(70.0, remaining), connect=min(10.0, remaining)),
                                )
                            finally:
                                duration = time.monotonic() - http_started
                                event["http_seconds"] = duration
                                metrics["http_seconds"] += duration
                            try:
                                body = response.json()
                            except ValueError:
                                body = None
                            raw_name = "admission-response-" + uuid.uuid4().hex + ".json"
                            save(
                                directory / raw_name,
                                {
                                    "status": response.status_code,
                                    "headers": {
                                        k: response.headers[k]
                                        for k in ["retry-after", "content-type", "x-request-id"]
                                        if k in response.headers
                                    },
                                    "body": body if body is not None else response.text,
                                },
                            )
                            event.update(
                                http_status=response.status_code, code=_code(body), private_response_file=raw_name
                            )
                            server_delay = retry_after_seconds(response.headers.get("retry-after"))
                            task_scoped = _task_concurrency(response, body, task)
                            if (
                                response.is_success
                                and isinstance(body, dict)
                                and isinstance(body.get("id"), str)
                                and body["id"]
                            ):
                                save(operation_path, body)
                                timing_path = directory / "timing.json"
                                timing = (
                                    read(timing_path)
                                    if timing_path.exists()
                                    else {"stage": stage, "task": task, "started_utc": intent["started_utc"]}
                                )
                                timing.update(
                                    accepted_utc=timing.get("accepted_utc") or utc_now(), operation_id=body["id"]
                                )
                                save(timing_path, timing)
                                event["operation_id"] = body["id"]
                                audit["attempts"].append(event)
                                audit.update(status="accepted", accepted_utc=utc_now(), operation_id=body["id"])
                                _save_audit(audit_path, audit, metrics["session_id"], operation_path)
                                save(state_path, _update_state(state, task, 1.0, "submission_spacing"))
                                return body
                            if not response.is_success and response.status_code not in (429, 500, 502, 503, 504):
                                audit["attempts"].append(event)
                                raise AtlasError(
                                    public_service_error(
                                        json.dumps(body) if body is not None else str(response.status_code)
                                    )
                                )
                            if response.is_success:
                                event["code"] = "INVALID_SUCCESS_RESPONSE"
                        except httpx.TransportError as error:
                            event.update(http_status=None, code="TRANSPORT_ERROR", error_type=type(error).__name__)
                        pause = (
                            min(120.0, 30.0 * 2 ** (number - 1)) if server_delay is None else server_delay
                        ) + random.uniform(0.05, 1.0)
                        event.update(wait_seconds=pause, cooldown_scope="task" if task_scoped else "account")
                        audit["attempts"].append(event)
                        _save_audit(audit_path, audit, metrics["session_id"], operation_path)
                        state = _update_state(state, task, pause, event["code"], task_scoped=task_scoped)
                        save(state_path, state)
                        pause, limiting = _pending(state, task)
                if number >= attempts:
                    raise AtlasError(
                        "World Labs admission reached its retry limit. Retry this job later with its saved request."
                    )
                client.progress(
                    stage,
                    "running",
                    "World Labs is temporarily busy. Retrying the saved request after the service delay.",
                )
                wait_event = dict(limiting, utc=utc_now(), requested_seconds=pause)
                metrics["cooldowns"].append(wait_event)
                waiting = time.monotonic()
                try:
                    _wait(client, pause, deadline)
                finally:
                    wait_event["elapsed_seconds"] = time.monotonic() - waiting
                    metrics["cooldown_wait_seconds"] += wait_event["elapsed_seconds"]
        raise AtlasError("World Labs admission did not return an operation.")
    except BaseException as error:
        audit.update(status="interrupted", last_interrupted_utc=utc_now(), error_type=type(error).__name__)
        _save_audit(audit_path, audit, metrics["session_id"], operation_path)
        raise
    finally:
        metrics.update(finished_utc=utc_now(), elapsed_seconds=time.monotonic() - started)
        _save_audit(audit_path, audit, metrics["session_id"], operation_path)
