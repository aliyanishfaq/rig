"""Run the API and single durable worker together on one persistent Fly Machine."""

from __future__ import annotations
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    if os.environ.get("RIG_AUTH_MODE", "local") == "local":
        raise SystemExit("The hosted service requires authenticated mode.")
    for name in ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "RIG_CREDENTIAL_ENCRYPTION_KEY", "RIG_ASSET_SIGNING_KEY"):
        if not os.environ.get(name):
            raise SystemExit(f"Configure {name} as a Fly secret before starting.")
    os.umask(0o077)
    Path(os.environ.get("TMPDIR", "/data/tmp")).mkdir(parents=True, exist_ok=True)
    models = Path("/data/models")
    if not models.exists():
        models.symlink_to("/opt/models", target_is_directory=True)
    children = []

    def stop(signum, frame):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        for command in (
            [
                sys.executable,
                "-m",
                "uvicorn",
                "rig_pipeline.api:app",
                "--host",
                "0.0.0.0",
                "--port",
                "8008",
                "--no-access-log",
            ],
            [sys.executable, "-m", "rig_pipeline.worker"],
        ):
            children.append(subprocess.Popen(command, start_new_session=True))
        while all(child.poll() is None for child in children):
            time.sleep(1)
        raise RuntimeError("A service exited; restarting the Machine will recover the queue.")
    except KeyboardInterrupt:
        return 0
    finally:
        # Worker handles SIGTERM by checkpointing interruption and cancelling its stages.
        for child in reversed(children):
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
        deadline = time.monotonic() + 50
        for child in reversed(children):
            try:
                child.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


if __name__ == "__main__":
    raise SystemExit(main())
