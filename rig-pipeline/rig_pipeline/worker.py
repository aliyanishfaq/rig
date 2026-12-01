"""One durable worker, independent of API/UI lifetimes."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time
import traceback

from .config import Settings
from .store import Store, now, seconds


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, default=str, allow_nan=False) + "\n")
    temp.replace(path)


def safe_message(value):
    # Provider logs remain private. Public state never includes signed download URLs.
    message = re.sub(r"https?://\S+", "[service URL]", str(value))
    message = re.sub(
        r"""(?i)(["'](?:api[-_ ]?key|token|secret|authorization)["']\s*:\s*)(["'])(.*?)\2""", r'\1"[redacted]"', message
    )
    message = re.sub(r"(?i)(bearer\s+|(?:api[-_ ]?key|token|secret)\s*[:=]\s*)[^\s,;]+", r"\1[redacted]", message)
    return message[:1000]


def preflight(settings):
    def processing_check():
        from .processing import preflight as processing_preflight

        return processing_preflight(settings.processing_options())

    def provider_check():
        from .providers import preflight as provider_preflight

        return provider_preflight()

    checks = []
    for check in (processing_check, provider_check):
        try:
            result = check()
            checks.extend(result.get("checks", []) if isinstance(result, dict) else result)
        except Exception:
            checks.append(
                {
                    "name": "Dependency inspection",
                    "ok": False,
                    "detail": "Preflight failed; see the private worker log.",
                }
            )
            traceback.print_exc()
    result = {"ready": bool(checks) and all(c["ok"] for c in checks), "checks": checks, "checked_at": now()}
    atomic_json(settings.data_dir / "preflight.json", result)
    return result


def run_job(settings, store, job):
    from .processing import prepare, publish_and_render
    from .providers import build_world

    directory = settings.data_dir / "jobs" / job["id"]
    from .recipes import STREET_RECIPES

    if job["options"].get("street_recipe") not in STREET_RECIPES:
        raise ValueError("This retired recipe cannot run. Create an Standard or Ultra job.")
    options = {**settings.processing_options(), **job["options"]}

    def emit(name, status="running", detail=""):
        store.stage(job["id"], str(name), status, safe_message(detail))

    inputs = {role: Path(record["path"]) for role, record in job["inputs"].items()}
    emit("validate_inputs", "running", "Checking immutable uploaded files.")
    for role, path in inputs.items():
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                h.update(chunk)
        if h.hexdigest() != job["inputs"][role]["sha256"]:
            raise ValueError(f"{role}: stored input changed; create a new job with the original footage.")
    emit("validate_inputs", "succeeded", "Six stored video hashes match the submission.")
    prepared = prepare(directory, inputs, options, emit)
    quality = options.get("quality", "draft")
    traffic_enabled = options.get("traffic") == "fitted_meshes"
    cancellation = threading.Event()
    options["cancel_event"] = cancellation
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rig-traffic")
    traffic_future = None
    try:
        if traffic_enabled:
            from .processing import prepare_traffic

            traffic_future = pool.submit(prepare_traffic, directory, prepared, options, emit)

        def with_traffic():
            if traffic_future is not None:
                options["traffic_manifest"] = str(traffic_future.result())

        def replay_ready(replay):
            summary = verify_interactive_replay(replay)
            store.publish_replay_preview(
                job["id"],
                {
                    "interactive_elapsed_seconds": seconds(job["created_at"]),
                    "summary": {"quality": "fast", "traffic": options.get("traffic", "ego_only"), **summary},
                },
            )

        def final_replay_ready(replay):
            emit("verify_final_replay", "running", "Checking the complete refined interactive world.")
            summary = verify_interactive_replay(replay)
            store.publish_final_replay(
                job["id"],
                {
                    "interactive_elapsed_seconds": seconds(job["created_at"]),
                    "summary": {"quality": quality, "traffic": options.get("traffic", "ego_only"), **summary},
                },
            )
            emit("verify_final_replay", "succeeded", "The final world is available while its movie is being rendered.")

        def preview_ready(preview_world):
            # Wait for actual tracked traffic before showing the first replay.
            # Refinement may continue concurrently; its outputs have separate paths.
            if store.get(job["id"]).get("preview", {}).get("ready_at"):
                return
            with_traffic()
            preview_options = {**options, "publication_name": "preview", "on_replay_ready": replay_ready}
            preview_emit = lambda name, status="running", detail="": emit("preview_" + name, status, detail)
            output = publish_and_render(directory, prepared, preview_world, preview_options, preview_emit)
            result, finished = verify_publication(
                directory / "artifacts/preview", output, preview_world, options, job, store, preview_emit, preview=True
            )
            store.publish_preview(
                job["id"],
                {
                    "elapsed_seconds": seconds(job["created_at"], finished),
                    "warnings": result["warnings"],
                    "summary": result["summary"],
                },
            )

        provider_options = {"quality": quality, "progress": emit}
        if options.get("street_recipe"):
            provider_options["street_recipe"] = options["street_recipe"]
        if quality == "hybrid":
            provider_options["on_preview"] = preview_ready
        world = build_world(directory, prepared, **provider_options)
        with_traffic()
        publication_options = (
            {**options, "publication_name": "preview", "on_replay_ready": replay_ready}
            if quality == "fast"
            else {**options, "on_replay_ready": final_replay_ready}
        )
        if quality != "fast":
            # A resumed publication can replace the directory. Revoke access
            # before that operation and re-advertise only after verification.
            store.invalidate_final_replay(job["id"])
        output = publish_and_render(directory, prepared, world, publication_options, emit)
        if quality == "fast":
            # Publish the world during encoding, then promote the verified
            # publication without encoding the same movie a second time.
            preview_result, preview_finished = verify_publication(
                directory / "artifacts/preview", output, world, options, job, store, emit, preview=True
            )
            store.publish_preview(
                job["id"],
                {
                    "elapsed_seconds": seconds(job["created_at"], preview_finished),
                    "warnings": preview_result["warnings"],
                    "summary": preview_result["summary"],
                },
            )
        result, finished = verify_publication(directory / "artifacts", output, world, options, job, store, emit)
        store.finish(job["id"], "succeeded", result=result, finished_at=finished)
        from .credentials import JobCredentials

        JobCredentials(settings.data_dir).delete(directory)
    except BaseException:
        cancellation.set()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def verify_interactive_replay(replay):
    """Only expose complete local worlds; unfinished movies remain unavailable."""
    replay = Path(replay).resolve()
    if not (replay / "index.html").is_file():
        raise ValueError("Interactive replay index is missing")
    for path in replay.rglob("*"):
        if path.is_symlink() or not path.resolve().is_relative_to(replay):
            raise ValueError("Interactive replay must be self-contained")
    data = json.loads((replay / "worlds.json").read_text())
    if not data.get("worlds") or not data.get("actors"):
        raise ValueError("Interactive replay needs world and actor assets")
    if data.get("defaultWorld") not in {w["id"] for w in data["worlds"]}:
        raise ValueError("Interactive replay default world is missing")
    for item in [*data["worlds"], *data["actors"]]:
        path = (replay / item["file"]).resolve()
        if not path.is_relative_to(replay) or not path.is_file() or not path.stat().st_size:
            raise ValueError("Interactive replay asset is missing or external")
    ego = data.get("egoActor")
    return {
        "moving_actor_count": len(data["actors"]),
        "traffic_actor_count": sum(a["id"] != ego for a in data["actors"]),
    }


def verify_publication(artifacts, output, world, options, job, store, emit, preview=False):
    """Only expose an immutable, completely verified publication directory."""
    emit("verify_outputs", "running", "Checking video duration and self-contained replay assets.")
    artifacts.mkdir(exist_ok=True, parents=True)
    for field, filename in (("video_path", "video.mp4"), ("poster_path", "poster.jpg")):
        source = Path(output[field]).resolve()
        destination = artifacts / filename
        if source != destination.resolve():
            shutil.copy2(source, destination)
        if not destination.is_file() or not destination.stat().st_size:
            raise ValueError(f"Missing rendered {filename}.")
    replay = Path(output["replay_dir"]).resolve()
    if replay != (artifacts / "replay").resolve():
        shutil.copytree(replay, artifacts / "replay", dirs_exist_ok=True, symlinks=False)
    for path in list((artifacts / "replay").rglob("*")):
        if path.is_symlink():
            target = path.resolve()
            path.unlink()
            if target.is_dir():
                shutil.copytree(target, path, symlinks=False)
            else:
                shutil.copy2(target, path)
    if not (artifacts / "replay/index.html").is_file():
        raise ValueError("Interactive replay index is missing.")
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,nb_frames:format=duration",
            "-of",
            "json",
            str(artifacts / "video.mp4"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    metadata = json.loads(probe.stdout)
    actual = float(metadata["format"]["duration"])
    if abs(actual - options["duration_seconds"]) > 0.3 or not metadata.get("streams"):
        raise ValueError("Rendered video duration does not match the requested moving sequence.")
    warnings = list(dict.fromkeys([*world.get("warnings", []), *output.get("warnings", [])]))
    summary = {
        "quality": "fast" if preview else options.get("quality", "draft"),
        "traffic": options.get("traffic", "ego_only"),
        "moving_actor_count": output.get("moving_actor_count"),
        "traffic_actor_count": output.get("traffic_actor_count"),
    }
    result = {"warnings": warnings, "video_metadata": metadata, "summary": summary}
    emit("verify_outputs", "succeeded", "Video and persistent interactive replay are ready for review.")
    completed = store.get(job["id"])
    finished_at = now()
    atomic_json(
        artifacts / "timings.json",
        {
            "job_id": job["id"],
            "recipe_version": job["recipe_version"],
            "publication": "preview" if preview else "final",
            "summary": summary,
            "created_at": completed["created_at"],
            "finished_at": finished_at,
            "total_seconds": seconds(completed["created_at"], finished_at),
            "initial_interactive_seconds": completed.get("preview", {}).get("interactive_elapsed_seconds"),
            "final_interactive_seconds": completed.get("final_replay", {}).get("interactive_elapsed_seconds"),
            "initial_video_seconds": (
                seconds(completed["created_at"], finished_at)
                if preview
                else completed.get("preview", {}).get("elapsed_seconds")
            ),
            "stages": completed["stages"],
            "source_duration_seconds": options["duration_seconds"],
            "review_status": "pending",
            "note": "Server timings include API ingress and multipart parsing; client-side preparation is not included. Parallel stage durations overlap and must not be summed as wall time.",
        },
    )
    return result, finished_at


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="Process at most one queued job.")
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    settings = Settings.from_env()
    settings.initialize()
    if args.preflight:
        result = preflight(settings)
        print(json.dumps(result))
        return 0 if result["ready"] else 1
    with (settings.data_dir / "worker.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A worker already owns this queue.")
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        store = Store(settings.data_dir)
        store.recover()
        stop = threading.Event()

        def heartbeat():
            while not stop.is_set():
                store.heartbeat()
                stop.wait(3)

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()

        def interrupted(signum, frame):
            raise KeyboardInterrupt()

        signal.signal(signal.SIGTERM, interrupted)
        current = None
        try:
            ready = False
            next_preflight = 0.0
            while True:
                if not ready and time.monotonic() >= next_preflight:
                    ready = preflight(settings)["ready"]
                    next_preflight = time.monotonic() + 15
                if not ready:
                    if args.once:
                        return 1
                    # Keep /health and the UI available while dependencies are
                    # configured, but never claim a job until checks succeed.
                    stop.wait(1)
                    continue
                current = store.claim()
                if current:
                    try:
                        run_job(settings, store, current)
                    except Exception as exc:
                        directory = settings.data_dir / "jobs" / current["id"]
                        (directory / "failure.log").write_text(traceback.format_exc())
                        store.finish(current["id"], "failed", error=safe_message(exc))
                    current = None
                if args.once:
                    break
                stop.wait(1)
        except KeyboardInterrupt:
            if current:
                store.finish(
                    current["id"],
                    "interrupted",
                    error="Worker stopped; retry resumes saved stages and provider operations.",
                )
        finally:
            stop.set()
            thread.join(timeout=5)
            with store.connect() as db:
                db.execute("DELETE FROM worker")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
