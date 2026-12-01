"""Private, resumable Atlas CLI operations with immutable submission intents."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
import jsonschema

SCHEMA_URL = "https://api.atlas.worldlabs.ai/api/v2/openapi.json"
TASKS = {"atlasChisel", "atlasGenerate", "posedImages2Splats"}


class AtlasError(RuntimeError):
    """Message is safe for job status; service bodies stay in private files."""

    def __init__(self, message, *, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        os.chmod(temporary, 0o600)
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


def cli_environment(api_key=None, *, require_key=True):
    executable = os.environ.get("WORLDLABS_CLI") or shutil.which("worldlabs")
    if not executable or not Path(executable).is_file():
        raise AtlasError("World Labs CLI is missing. Install worldlabs or configure WORLDLABS_CLI.")
    environment = os.environ.copy()
    key = api_key or environment.get("WLT_API_KEY") or environment.get("WORLDLABS_API_KEY")
    if not key:
        # Match the existing local private setup, without importing a research run.
        explicit = environment.get("RIG_ENV_FILE")
        candidates = (
            [Path(explicit)]
            if explicit
            else [Path(__file__).resolve().parents[2] / ".env", Path(__file__).resolve().parents[3] / ".env"]
        )
        for candidate in candidates:
            if not candidate.is_file():
                continue
            for line in candidate.read_text(encoding="utf-8").splitlines():
                match = re.match(r"^\s*(?:export\s+)?(?:WORLDLABS_API_KEY|WLT_API_KEY)\s*=\s*(.*)$", line)
                if match:
                    try:
                        values = shlex.split(match.group(1), comments=True)
                    except ValueError:
                        values = []
                    if len(values) == 1 and values[0]:
                        key = values[0]
                        break
            if key:
                break
    if not key and require_key:
        raise AtlasError("World Labs API access is not configured. Set WORLDLABS_API_KEY or WLT_API_KEY on the server.")
    environment.pop("WORLDLABS_API_KEY", None)
    if key:
        environment["WLT_API_KEY"] = key
    return executable, environment


def schema_document(directory):
    """Snapshot the public official schema per job; retries keep that snapshot."""
    directory = Path(directory)
    path = directory / "official-schema.json"
    if path.exists():
        document = read(path)
        receipt = read(directory / "official-schema-receipt.json")
        if digest(path) != receipt["sha256"]:
            raise AtlasError("The saved Atlas schema changed; restore the job checkpoint before retrying.")
        return document
    source = os.environ.get("RIG_ATLAS_SCHEMA")
    try:
        if source:
            document = read(Path(source))
            basis = "Configured local OpenAPI schema"
        else:
            response = httpx.get(SCHEMA_URL, timeout=30, follow_redirects=True)
            response.raise_for_status()
            document = response.json()
            basis = SCHEMA_URL
        for task in TASKS:
            document["paths"][f"/api/v2/tasks:{task}"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    except Exception:
        raise AtlasError(
            "Could not load the official Atlas API schema. Check network access or RIG_ATLAS_SCHEMA."
        ) from None
    save(path, document)
    save(
        directory / "official-schema-receipt.json",
        {"source": basis, "retrieved_utc": utc_now(), "sha256": digest(path)},
    )
    return document


def validate_request(document, task, request):
    if task not in TASKS:
        raise AtlasError("Unsupported Atlas pipeline task.")
    schema = document["paths"][f"/api/v2/tasks:{task}"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    schema = {**schema, "components": document["components"]}
    try:
        jsonschema.Draft202012Validator(schema).validate(request)
    except jsonschema.ValidationError as exc:
        field = ".".join(str(value) for value in exc.absolute_path) or "request"
        raise AtlasError(f"Atlas request validation failed at {field}.") from None


def local_asset(directory, asset):
    """Only downloaded local paths may reach decoding, never a signed URL."""
    base = Path(directory).resolve()
    if not isinstance(asset, dict) or not asset.get("path"):
        raise AtlasError("Atlas download is missing a required local asset.")
    path = (base / asset["path"]).resolve()
    if not path.is_relative_to(base) or not path.is_file() or not path.stat().st_size:
        raise AtlasError("Atlas downloaded asset is missing or outside its job directory.")
    return path


def _download_valid(directory):
    path = Path(directory) / "operation.json"
    if not path.exists():
        return False
    try:
        operation = read(path)
        if not operation.get("done") or operation.get("error"):
            return False
        found = []

        def visit(value):
            if isinstance(value, dict):
                if "path" in value and ("assetId" in value or "url" in value):
                    found.append(local_asset(directory, value))
                for item in value.values():
                    visit(item)
            elif isinstance(value, list):
                for item in value:
                    visit(item)

        visit(operation["response"])
        return bool(found)
    except (KeyError, ValueError, AtlasError):
        return False


def transient_service_error(raw):
    """Classify transport/read failures without changing billable retry policy."""
    if any(marker in raw for marker in ("CREDITS_UNAVAILABLE", "SPEND_LIMIT_EXCEEDED", "UNAUTHENTICATED")):
        return False
    network = (
        r"(?i)\b(fetch failed|ECONNRESET|ETIMEDOUT|EAI_AGAIN|ENOTFOUND|socket hang up|UNAVAILABLE|DEADLINE_EXCEEDED)\b"
    )
    http = r"(?i)(?:status(?:Code| code)?|HTTP)[\s\"':=]+(?:429|500|502|503|504)\b"
    return bool(re.search(network, raw) or re.search(http, raw))


def public_service_error(raw):
    for marker, message in [
        ("CREDITS_UNAVAILABLE", "World Labs API credits are unavailable for this project."),
        ("SPEND_LIMIT_EXCEEDED", "The World Labs project spending limit was reached."),
        ("UNAUTHENTICATED", "World Labs rejected the configured API credentials."),
        ("401", "World Labs rejected the configured API credentials."),
        ("429", "World Labs is rate limiting requests. Retry this job to resume its saved operation."),
    ]:
        if marker in raw:
            return message
    return "World Labs could not complete this stage. Retry the job to resume its saved request; private diagnostics are retained."


def public_operation_error(error):
    """A failed accepted operation is terminal, even when its cause was a timeout."""
    details = error.get("details", []) if isinstance(error, dict) else []
    timed_out = isinstance(details, list) and any(
        isinstance(detail, dict) and detail.get("reason") == "EXECUTION_TIMEOUT" for detail in details
    )
    reason = (
        "World Labs ended this operation after its execution deadline."
        if timed_out
        else "World Labs reported a terminal failure for this operation."
    )
    return reason + " This operation cannot be resumed; a replacement is not submitted automatically."


class AtlasClient:
    def __init__(self, directory, progress):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.directory, 0o700)
        self.progress = progress
        from ..credentials import key_for_provider

        personal_key = key_for_provider(self.directory)
        self.executable, self.environment = cli_environment(personal_key) if personal_key else cli_environment()
        self.schema = schema_document(self.directory)
        self.poll_seconds = max(1, float(os.environ.get("RIG_ATLAS_POLL_SECONDS", "5")))
        self.cancel_event = None

    def redact(self, value):
        key = getattr(self, "environment", {}).get("WLT_API_KEY")
        return value.replace(key, "[redacted]") if key else value

    def check_cancelled(self):
        if getattr(self, "cancel_event", None) is not None and self.cancel_event.is_set():
            raise AtlasError("Processing stopped. Accepted Atlas operations remain checkpointed for a later resume.")

    def cli(self, label, arguments, timeout=90):
        self.check_cancelled()
        logs = self.directory / "logs"
        logs.mkdir(exist_ok=True, mode=0o700)
        log = logs / f"{label}-{time.time_ns()}.log"
        try:
            result = subprocess.run(
                [self.executable, "--json", *arguments],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self.environment,
            )
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout or b""
            if isinstance(output, bytes):
                output = output.decode("utf-8", errors="replace")
            log.write_text(self.redact(output), encoding="utf-8")
            os.chmod(log, 0o600)
            raise AtlasError(
                "World Labs request timed out. Retry this job to recover the same saved operation.", retryable=True
            ) from None
        except OSError:
            raise AtlasError("The World Labs CLI could not start on the server.") from None
        raw = result.stderr + "\n" + result.stdout
        log.write_text(self.redact(raw), encoding="utf-8")
        os.chmod(log, 0o600)
        try:
            response = json.loads(result.stdout)
            readable = True
        except ValueError:
            response, readable = None, False
        if result.returncode:
            # The official CLI exits nonzero for a successfully fetched failed
            # operation. Return that exact terminal checkpoint to run(), rather
            # than confusing the task failure with a failed transport/read.
            if (
                arguments[:2] == ["operations", "get"]
                and len(arguments) > 2
                and isinstance(response, dict)
                and response.get("id") == arguments[2]
                and response.get("done") is True
                and isinstance(response.get("error"), dict)
                and response["error"]
            ):
                return response
            raise AtlasError(public_service_error(raw), retryable=transient_service_error(raw))
        if not readable:
            raise AtlasError(
                "World Labs returned an unreadable response. Retry this job using its saved checkpoint."
            ) from None
        return response

    def upload(self, path, mime="image/png"):
        path = Path(path)
        key = digest(path)
        cache_path = self.directory / "uploads.json"
        cache = read(cache_path) if cache_path.exists() else {}
        if key not in cache:
            result = self.cli("upload", ["assets", "upload", str(path), "--mime", mime], timeout=180)
            if not result.get("id"):
                raise AtlasError("World Labs upload did not return an asset identifier.")
            cache[key] = {"assetId": result["id"], "sha256": key, "bytes": path.stat().st_size}
            save(cache_path, cache)
        return {"assetId": cache[key]["assetId"]}

    def upload_many(self, paths, mime="image/png", *, workers=4):
        """Bounded parallel network calls; only the caller commits the shared cache."""
        paths = [Path(path) for path in paths]
        keys = [digest(path) for path in paths]
        unique = dict(zip(keys, paths))
        cache_path = self.directory / "uploads.json"
        cache = read(cache_path) if cache_path.exists() else {}
        missing = [(key, path) for key, path in unique.items() if key not in cache]
        failures = []
        with ThreadPoolExecutor(max_workers=max(1, min(4, workers))) as pool:
            futures = {
                pool.submit(self.cli, "upload", ["assets", "upload", str(path), "--mime", mime], 180): (key, path)
                for key, path in missing
            }
            for future in as_completed(futures):
                key, path = futures[future]
                try:
                    result = future.result()
                    if not result.get("id"):
                        raise AtlasError("World Labs upload did not return an asset identifier.")
                    cache[key] = {"assetId": result["id"], "sha256": key, "bytes": path.stat().st_size}
                    save(cache_path, cache)
                except Exception as exc:
                    failures.append(exc)
        if failures:
            raise failures[0]
        return [{"assetId": cache[key]["assetId"]} for key in keys]

    def poll_operation(self, operation_id, stage):
        """Retry only GET of the same accepted operation, at most four attempts."""
        for attempt in range(4):
            self.check_cancelled()
            try:
                return self.cli(stage + "-poll", ["operations", "get", operation_id, "--timeout", "15"], timeout=20)
            except AtlasError as exc:
                if not getattr(exc, "retryable", False) or attempt == 3:
                    raise
                delay = 2**attempt
                receipt_path = self.directory / stage / "poll-retries.json"
                receipt = (
                    read(receipt_path) if receipt_path.exists() else {"operation_id": operation_id, "attempts": []}
                )
                receipt["attempts"].append(
                    {
                        "utc": utc_now(),
                        "retry_number": attempt + 1,
                        "backoff_seconds": delay,
                        "message": str(exc),
                        "request": "operations get",
                    }
                )
                save(receipt_path, receipt)
                self.progress(
                    stage, "running", f"Temporary network interruption; retrying the same operation ({attempt + 2}/4)."
                )
                if getattr(self, "cancel_event", None) is not None:
                    self.cancel_event.wait(delay)
                    self.check_cancelled()
                else:
                    time.sleep(delay)

    def submit_task(self, task, request, stage, intent):
        from .admission import submit_saved

        return submit_saved(self, task, request, stage, intent)

    def run(self, task, request, stage, *, timeout_seconds=2400):
        self.check_cancelled()
        self.progress(stage, "running", "Validating the Atlas request before any service submission.")
        validate_request(self.schema, task, request)
        directory = self.directory / stage
        directory.mkdir(exist_ok=True, mode=0o700)
        request_path = directory / "request.json"
        canonical = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        request_hash = hashlib.sha256(canonical).hexdigest()
        intent_path = directory / "submission.json"
        if intent_path.exists():
            intent = read(intent_path)
            if intent["task"] != task or intent["request_sha256"] != request_hash:
                raise AtlasError(
                    "Atlas inputs changed after submission. Start a new job rather than reusing this checkpoint."
                )
        else:
            identity = f"{self.directory.resolve()}|{stage}|{task}|{request_hash}"
            intent = {
                "task": task,
                "request_sha256": request_hash,
                "idempotency_key": "rig-pipeline-" + hashlib.sha256(identity.encode()).hexdigest(),
                "started_utc": utc_now(),
            }
            save(request_path, request)
            save(intent_path, intent)
        # Never change the saved request or intent after a submission attempt.
        if not request_path.exists() or read(request_path) != request:
            raise AtlasError("The saved Atlas request is missing or changed.")
        self.progress(
            stage,
            "running",
            "Resuming the saved Atlas operation."
            if (directory / "operation.json").exists()
            else "Submitting to World Labs.",
        )
        operation_path = directory / "operation.json"
        timing_path = directory / "timing.json"
        timing = (
            read(timing_path)
            if timing_path.exists()
            else {"stage": stage, "task": task, "started_utc": intent["started_utc"]}
        )
        if operation_path.exists():
            operation = read(operation_path)
        else:
            # An interrupted call reuses this exact key, including when no operation ID was received.
            operation = self.submit_task(task, request, stage, intent)
            if not operation.get("id"):
                raise AtlasError("World Labs submission returned no operation identifier.")
            save(operation_path, operation)
            timing = read(timing_path) if timing_path.exists() else timing
            timing.update(accepted_utc=timing.get("accepted_utc") or utc_now(), operation_id=operation["id"])
            save(timing_path, timing)
        poll_started = time.monotonic()
        while not operation.get("done"):
            if time.monotonic() - poll_started > timeout_seconds:
                raise AtlasError(
                    "World Labs is still processing. Retry this job to resume the existing operation without resubmitting."
                )
            if getattr(self, "cancel_event", None) is not None:
                self.cancel_event.wait(self.poll_seconds)
                self.check_cancelled()
            else:
                time.sleep(self.poll_seconds)
            operation = self.poll_operation(operation["id"], stage)
            save(operation_path, operation)
        if operation.get("error"):
            finished = timing.get("finished_utc") if timing.get("status") == "failed" else utc_now()
            timing.update(status="failed", finished_utc=finished, operation_id=operation["id"])
            save(timing_path, timing)
            message = public_operation_error(operation["error"])
            self.progress(stage, "failed", message)
            raise AtlasError(message)
        outputs = directory / "outputs"
        if not _download_valid(outputs):
            temporary = directory / ("download-" + uuid.uuid4().hex)
            receipt = self.cli(
                stage + "-download",
                ["operations", "download", operation["id"], "--out", str(temporary), "--timeout", "300"],
                timeout=330,
            )
            if not _download_valid(temporary):
                raise AtlasError("World Labs outputs did not download completely. Retry to resume the same operation.")
            if outputs.exists():
                outputs.rename(directory / ("partial-" + uuid.uuid4().hex))
            temporary.rename(outputs)
            save(directory / "download.json", receipt)
        finished = timing.get("finished_utc") if timing.get("status") == "succeeded" else utc_now()
        timing.update(
            status="succeeded",
            finished_utc=finished,
            operation_id=operation["id"],
            elapsed_seconds=(
                dt.datetime.fromisoformat(finished) - dt.datetime.fromisoformat(timing["started_utc"])
            ).total_seconds(),
        )
        save(timing_path, timing)
        self.progress(stage, "succeeded", "World Labs outputs downloaded and checkpointed.")
        return read(outputs / "operation.json"), outputs
