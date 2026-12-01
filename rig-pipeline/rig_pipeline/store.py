"""SQLite queue; all job transitions and stage receipts are transactional."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import time


def now():
    return datetime.now(timezone.utc).isoformat()


def seconds(start, end=None):
    return max(0.0, (datetime.fromisoformat(end or now()) - datetime.fromisoformat(start)).total_seconds())


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "jobs.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    fingerprint TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
                    payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS worker (id INTEGER PRIMARY KEY CHECK(id=1), heartbeat REAL NOT NULL);
            """)
            for suffix in ("", "-wal", "-shm"):
                path = Path(str(self.path) + suffix)
                if path.exists():
                    path.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def create(self, job, key, fingerprint):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise ValueError("This Idempotency-Key was used for different files or options.")
                return json.loads(existing["payload"]), False
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
                (job["id"], key, fingerprint, job["status"], job["created_at"], json.dumps(job)),
            )
        return job, True

    def get(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, limit=40):
        with self.connect() as db:
            return [
                json.loads(r[0])
                for r in db.execute("SELECT payload FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
            ]

    def list_for_owner(self, owner_id, limit=40):
        with self.connect() as db:
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT payload FROM jobs WHERE json_extract(payload, '$.owner_id') IS ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (owner_id, limit),
                )
            ]

    def mutate(self, job_id, fn):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            job = json.loads(row[0])
            fn(job)
            db.execute("UPDATE jobs SET status=?,payload=? WHERE id=?", (job["status"], json.dumps(job), job_id))
        return job

    def claim(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                return None
            job = json.loads(row[0])
            at = now()
            queued_at = job.get("queued_at", job["created_at"])
            queue = next((s for s in job["stages"] if s["name"] == "queue"), None)
            if queue is None:
                queue = {"name": "queue", "started_at": queued_at, "elapsed_seconds": 0.0}
                job["stages"].append(queue)
            queue.update(
                status="succeeded",
                finished_at=at,
                elapsed_seconds=queue["elapsed_seconds"] + seconds(queued_at, at),
                detail="Time waiting for the worker, accumulated across attempts.",
            )
            job.update(
                status="running", started_at=job.get("started_at") or at, attempt_started_at=at, finished_at=None
            )
            job["attempt"] = job.get("attempt", 0) + 1
            db.execute("UPDATE jobs SET status='running',payload=? WHERE id=?", (json.dumps(job), job["id"]))
            return job

    def stage(self, job_id, name, status="running", detail=""):
        def change(job):
            stage = next((s for s in job["stages"] if s["name"] == name), None)
            if stage is None:
                stage = {
                    "name": name,
                    "status": "pending",
                    "started_at": None,
                    "finished_at": None,
                    "elapsed_seconds": 0.0,
                    "detail": "",
                }
                job["stages"].append(stage)
            if status == "running" and stage["status"] != "running":
                stage["started_at"] = stage["started_at"] or now()
                stage["active_since"] = now()
                stage["finished_at"] = None
            if status in ("succeeded", "failed", "interrupted"):
                if stage.get("active_since"):
                    stage["elapsed_seconds"] += seconds(stage.pop("active_since"))
                stage["finished_at"] = now()
            stage.update(status=status, detail=str(detail)[:1000])
            job["current_stage"] = name

        return self.mutate(job_id, change)

    def finish(self, job_id, status, result=None, error=None, finished_at=None, stage_cutoff=None):
        def change(job):
            at = finished_at or now()
            for s in job["stages"]:
                if s["status"] == "running":
                    active_since = s.pop("active_since", at)
                    stage_end = at
                    if stage_cutoff:
                        stage_end = max(
                            datetime.fromisoformat(active_since),
                            min(datetime.fromisoformat(stage_cutoff), datetime.fromisoformat(at)),
                        ).isoformat()
                        s["timing_note"] = (
                            "Interrupted active time is bounded by saved worker activity; offline time is excluded."
                        )
                    s["elapsed_seconds"] += seconds(active_since, stage_end)
                    s.update(status="interrupted" if status == "interrupted" else status, finished_at=stage_end)
            job.update(status=status, finished_at=at, error={"message": error} if error else None)
            if result:
                job["result"] = result
                job["warnings"] = result.get("warnings", [])

        return self.mutate(job_id, change)

    def recover(self):
        # Caller must own the OS worker lock, so no live worker can own these jobs.
        with self.connect() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM jobs WHERE status='running'")]
            heartbeat = db.execute("SELECT heartbeat FROM worker WHERE id=1").fetchone()
        for job_id in ids:
            job = self.get(job_id)
            cutoff = (
                datetime.fromtimestamp(heartbeat[0], timezone.utc).isoformat()
                if heartbeat
                else (job.get("started_at") or job["created_at"])
            )
            # Keep the overall wall-clock end at recovery time. Only the active
            # stage estimate excludes the time when no worker was alive.
            self.finish(
                job_id,
                "interrupted",
                error="The worker stopped. Retry resumes saved stages and provider operations.",
                stage_cutoff=cutoff,
            )

    def retry(self, job_id):
        def change(job):
            if job["status"] not in ("failed", "interrupted"):
                raise ValueError("Only failed or interrupted jobs can be retried.")
            job.update(status="queued", error=None, finished_at=None, queued_at=now(), current_stage="queue")

        return self.mutate(job_id, change)

    def review(self, job_id, decision, note):
        def change(job):
            if job["status"] != "succeeded":
                raise ValueError("Review requires a completed replay.")
            job["review"] = {"status": decision, "note": note, "updated_at": now()}

        return self.mutate(job_id, change)

    def publish_replay_preview(self, job_id, details):
        def change(job):
            preview = job.setdefault("preview", {})
            if not preview.get("replay_ready_at"):
                preview.update(replay_ready_at=now(), **details)

        return self.mutate(job_id, change)

    def publish_preview(self, job_id, details):
        def change(job):
            # A verified preview remains usable if later refinement is interrupted.
            # It is never a completed job or an approved result.
            job["preview"] = {**job.get("preview", {}), "ready_at": now(), **details}

        return self.mutate(job_id, change)

    def publish_final_replay(self, job_id, details):
        def change(job):
            # The verified world remains usable if movie encoding is interrupted.
            # This does not complete the job or permit a review before its movie.
            if not job.get("final_replay", {}).get("ready_at"):
                job["final_replay"] = {"ready_at": now(), **details}

        return self.mutate(job_id, change)

    def invalidate_final_replay(self, job_id):
        def change(job):
            replay = job.get("final_replay", {})
            if replay.get("ready_at"):
                replay["previous_ready_at"] = replay.pop("ready_at")

        return self.mutate(job_id, change)

    def heartbeat(self):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO worker VALUES (1,?)", (time.time(),))

    def alive(self):
        with self.connect() as db:
            row = db.execute("SELECT heartbeat FROM worker WHERE id=1").fetchone()
        return bool(row and time.time() - row[0] < 15)

    def public(self, job, base_url):
        job = json.loads(json.dumps(job))
        job.pop("inputs", None)
        result = job.pop("result", {})
        job["summary"] = result.get("summary", {})
        job.pop("attempt_started_at", None)
        job["elapsed_seconds"] = seconds(job["created_at"], job.get("finished_at"))
        for stage in job["stages"]:
            if stage.get("active_since"):
                stage["elapsed_seconds"] += seconds(stage.pop("active_since"))
        if job["status"] == "queued":
            queued_at = job.get("queued_at", job["created_at"])
            queue = next((s for s in job["stages"] if s["name"] == "queue"), None)
            if queue is None:
                queue = {"name": "queue", "started_at": queued_at, "elapsed_seconds": 0.0}
                job["stages"].append(queue)
            queue.update(
                status="running",
                finished_at=None,
                elapsed_seconds=queue["elapsed_seconds"] + seconds(queued_at),
                detail="Waiting for the local worker.",
            )
        base = f"{base_url}/jobs/{job['id']}"
        job["artifacts"] = {}
        job["active_stages"] = [s["name"] for s in job["stages"] if s["status"] == "running"]
        job["preview_artifacts"] = {}
        if job.get("preview", {}).get("replay_ready_at"):
            job["preview_artifacts"] = {
                "replay_url": base + "/preview/replay/",
                "credits_url": base + "/preview/replay/credits.html",
            }
        if job.get("preview", {}).get("ready_at"):
            preview = base + "/preview"
            job["preview_artifacts"] = {
                "video_url": preview + "/artifacts/video.mp4",
                "poster_url": preview + "/artifacts/poster.jpg",
                "replay_url": preview + "/replay/",
                "timing_url": preview + "/artifacts/timings.json",
                "credits_url": preview + "/replay/credits.html",
            }
        if job.get("final_replay", {}).get("ready_at"):
            job["artifacts"] = {"replay_url": base + "/replay/", "credits_url": base + "/replay/credits.html"}
        if job["status"] == "succeeded":
            job["artifacts"] = {
                "video_url": base + "/artifacts/video.mp4",
                "poster_url": base + "/artifacts/poster.jpg",
                "replay_url": base + "/replay/",
                "timing_url": base + "/artifacts/timings.json",
                "credits_url": base + "/replay/credits.html",
            }
        return job
