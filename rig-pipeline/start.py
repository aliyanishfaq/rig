"""Start the local API, durable worker and Next.js UI as one supervised session."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlsplit
import webbrowser


def local_api_endpoint(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise ValueError(
            "The local launcher requires RIG_API_URL=http://localhost:PORT (or another loopback address), without a path."
        )
    return parsed.hostname, parsed.port or 80


def read_health(url):
    try:
        with urllib.request.urlopen(url, timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def ui_alive():
    try:
        with urllib.request.urlopen("http://127.0.0.1:3000/api/health", timeout=1) as response:
            return response.status == 200 and json.load(response).get("app") == "rig-next"
    except OSError:
        return False


def process_table():
    """Read identities, not command lines (which may contain private arguments)."""
    result = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,pgid=,lstart="], capture_output=True, text=True, check=True, timeout=5
    )
    rows = {}
    for line in result.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            pid, parent, group = map(int, parts[:3])
            rows[pid] = {"parent": parent, "group": group, "started": parts[3]}
    return rows


class OwnedProcesses:
    """Remember only descendants of services started by this launcher.

    Numerical stages create their own sessions, so terminating just the service
    process group is insufficient. Birth identities also protect against PID reuse.
    """

    def __init__(self):
        self.processes = {}
        self.identities = {}

    def add(self, name, process):
        self.processes[name] = process
        self.refresh()

    def refresh(self):
        rows = process_table()
        live = {pid for pid, old in self.identities.items() if pid in rows and rows[pid]["started"] == old["started"]}
        for process in self.processes.values():
            if process.poll() is None and process.pid in rows:
                live.add(process.pid)
        while True:
            children = {pid for pid, row in rows.items() if row["parent"] in live}
            if children <= live:
                break
            live.update(children)
        self.identities.update({pid: rows[pid] for pid in live})
        return {pid: rows[pid] for pid in live}

    def _signal(self, sig):
        live = self.refresh()
        # Own service sessions also cover children born during the snapshot.
        # A group is signalled only while a matching owned identity occupies it.
        groups = {p.pid for p in self.processes.values()}
        for group in groups & {row["group"] for row in live.values()}:
            try:
                os.killpg(group, sig)
            except ProcessLookupError:
                pass
        # Include stage/browser descendants that started a separate session.
        for pid in live:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass

    def stop(self, grace_seconds=15):
        self._signal(signal.SIGTERM)
        deadline = time.monotonic() + grace_seconds
        while self.refresh() and time.monotonic() < deadline:
            time.sleep(0.05)
        self._signal(signal.SIGKILL)
        for process in self.processes.values():
            process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    package = root / "rig-pipeline"
    sys.path.insert(0, str(package))
    from rig_pipeline.config import Settings

    settings = Settings.from_env()
    api_host, api_port = local_api_endpoint(settings.api_url)
    settings.initialize()
    os.umask(0o077)
    logs = settings.data_dir / "logs"
    logs.mkdir(exist_ok=True)
    env = dict(
        os.environ,
        PYTHONUNBUFFERED="1",
        PYTHONPATH=os.pathsep.join([str(package), str(root / "reconstruction")]),
        RIG_PROJECT_ROOT=str(root),
        RIG_PIPELINE_DATA=str(settings.data_dir),
    )
    active = read_health(settings.api_url + "/health/live") or read_health(settings.api_url + "/health") or {}
    existing_api = active.get("status") == "ok" and "preflight" in active and "worker_alive" in active
    existing_ui = ui_alive()
    if existing_api and active.get("worker_alive") and existing_ui:
        print("Rig pipeline is already running at http://127.0.0.1:3000")
        if not args.no_browser:
            webbrowser.open("http://127.0.0.1:3000")
        return 0
    commands = {
        "api": [sys.executable, "-m", "uvicorn", "rig_pipeline.api:app", "--host", api_host, "--port", str(api_port)],
        "worker": [str(settings.python), "-m", "rig_pipeline.worker"],
        "web": ["npm", "--prefix", str(root / "rig-app"), "run", "dev"],
    }
    if existing_api:
        del commands["api"]
        if active.get("worker_alive"):
            del commands["worker"]
    if existing_ui:
        del commands["web"]
    elif not (root / "rig-app/node_modules/next/package.json").is_file():
        raise RuntimeError("Install the web app first: npm ci --prefix rig-app")
    processes, files = {}, []
    owned = OwnedProcesses()

    def stop(signum, frame):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, stop)
    try:
        for name, command in commands.items():
            stream = (logs / (name + ".log")).open("a")
            files.append(stream)
            processes[name] = subprocess.Popen(
                command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True
            )
            owned.add(name, processes[name])
        (settings.data_dir / "services.json").write_text(
            json.dumps({k: p.pid for k, p in processes.items()}, indent=2) + "\n"
        )
        print("Rig pipeline: http://127.0.0.1:3000", flush=True)
        print("API and docs: " + settings.api_url + "/docs", flush=True)
        print("Keep this Terminal open. Ctrl+C stops the services; queued jobs remain on disk.", flush=True)
        opened = False
        while True:
            owned.refresh()
            for name, process in processes.items():
                if process.poll() is not None:
                    raise RuntimeError(f"{name} exited ({process.returncode}). See {logs / (name + '.log')}")
            if not opened and not args.no_browser:
                try:
                    with urllib.request.urlopen("http://127.0.0.1:3000/api/health", timeout=1):
                        webbrowser.open("http://127.0.0.1:3000")
                    opened = True
                except Exception:
                    pass
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            owned.stop()
        finally:
            for stream in files:
                stream.close()


if __name__ == "__main__":
    raise SystemExit(main())
