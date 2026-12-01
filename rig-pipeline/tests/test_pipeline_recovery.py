"""Bounded local checks of timing boundaries and restart publication safety."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.formparsers import MultiPartParser

from rig_pipeline.api import create_app
from rig_pipeline.config import ROLES, Settings
from rig_pipeline.store import Store
from rig_pipeline import worker


BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)


def at(seconds):
    return (BASE_TIME + timedelta(seconds=seconds)).isoformat()


class PipelineRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = Settings(self.root, self.root)
        self.settings.initialize()

    def fixture(self):
        store = Store(self.root)
        directory = self.root / "jobs/test-job"
        directory.mkdir()
        inputs = {}
        for role in ROLES:
            path = directory / (role + ".mp4")
            path.write_bytes(role.encode())
            inputs[role] = {"path": str(path), "sha256": hashlib.sha256(role.encode()).hexdigest()}
        job = {"id": "test-job", "status": "queued", "created_at": at(0), "queued_at": at(0),
               "started_at": None, "finished_at": None, "stages": [], "inputs": inputs,
               "options": {"duration_seconds": 6., "offset_seconds": 0., "street_recipe": "chisel-exposure-handover-v4"}, "recipe_version": "test",
               "review": {"status": "pending"}}
        store.create(job, "test-key", "fingerprint")
        return store, job, directory

    def test_upload_stage_includes_multipart_parse_and_files_are_private(self):
        (self.root / "preflight.json").write_text('{"ready":true}')
        app = create_app(self.settings)
        original = MultiPartParser.parse

        async def slow_parse(parser):
            await asyncio.sleep(.03)
            return await original(parser)

        with patch.object(MultiPartParser, "parse", slow_parse), TestClient(app) as client:
            response = client.post("/jobs", files={role: (role + ".mp4", role.encode()) for role in ROLES}, headers={"Idempotency-Key": "test-key-001"})
        self.assertEqual(response.status_code, 202)
        job = response.json()
        self.assertGreaterEqual(job["stages"][0]["elapsed_seconds"], .03)
        directory = self.root / "jobs" / job["id"]
        for path in [self.root / "jobs.sqlite3", directory / "submission.json", *(directory / "inputs").iterdir()]:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)

    def test_non_quarter_second_request_rejected_before_job_creation(self):
        (self.root / "preflight.json").write_text('{"ready":true}')
        app = create_app(self.settings)
        with TestClient(app) as client:
            for duration in ("6.1", "6.0000001"):
                response = client.post("/jobs", files={role: (role + ".mp4", role.encode()) for role in ROLES}, data={"duration_seconds": duration}, headers={"Idempotency-Key": "test-key-001"})
                self.assertEqual(response.status_code, 422)
        self.assertEqual(app.state.store.list(), [])
        self.assertEqual(list((self.root / "jobs").iterdir()), [])

    def replay_fixture(self):
        store, _, directory = self.fixture()
        replay = directory / "artifacts/replay"
        replay.mkdir(parents=True)
        (replay / "index.html").write_text("<html>public replay</html>")
        (directory / "artifacts/processing.json").write_text('{"private_fixture":true}')
        store.finish("test-job", "succeeded")
        return replay

    def test_replay_encoded_parent_cannot_bypass_artifact_whitelist(self):
        self.replay_fixture()
        with TestClient(create_app(self.settings)) as client:
            self.assertEqual(client.get("/jobs/test-job/replay/").status_code, 200)
            response = client.get("/jobs/test-job/replay/%2e%2e/processing.json")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("private_fixture", response.text)

    def test_replay_symlink_cannot_expose_sibling_artifact(self):
        replay = self.replay_fixture()
        (replay / "sibling.json").symlink_to(replay.parent / "processing.json")
        with TestClient(create_app(self.settings)) as client:
            response = client.get("/jobs/test-job/replay/sibling.json")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("private_fixture", response.text)

    def test_queue_timing_accumulates_only_queued_intervals(self):
        store, _, _ = self.fixture()
        with patch("rig_pipeline.store.now", return_value=at(10)):
            first = store.claim()
        self.assertEqual(first["stages"][0]["elapsed_seconds"], 10.)
        store.finish("test-job", "failed", finished_at=at(12))
        with patch("rig_pipeline.store.now", return_value=at(20)):
            store.retry("test-job")
        with patch("rig_pipeline.store.now", return_value=at(25)):
            public = store.public(store.get("test-job"), "http://localhost:8008")
        self.assertEqual(public["stages"][0]["elapsed_seconds"], 15.)
        self.assertEqual(store.get("test-job")["stages"][0]["elapsed_seconds"], 10.)
        with patch("rig_pipeline.store.now", return_value=at(27)):
            second = store.claim()
        self.assertEqual(second["stages"][0]["elapsed_seconds"], 17.)
        self.assertEqual(second["attempt"], 2)

    def test_crash_recovery_excludes_offline_stage_time_but_keeps_wall_total(self):
        store, _, _ = self.fixture()
        with patch("rig_pipeline.store.now", return_value=at(2)):
            store.claim()
        with patch("rig_pipeline.store.now", return_value=at(10)):
            store.stage("test-job", "provider_generation")
        with patch("rig_pipeline.store.time.time", return_value=(BASE_TIME + timedelta(seconds=12)).timestamp()):
            store.heartbeat()
        with patch("rig_pipeline.store.now", return_value=at(100)):
            store.recover()
        state = store.get("test-job")
        stage = next(stage for stage in state["stages"] if stage["name"] == "provider_generation")
        self.assertEqual(stage["elapsed_seconds"], 2.)
        self.assertEqual(stage["finished_at"], at(12))
        self.assertEqual(state["finished_at"], at(100))
        self.assertEqual(store.public(state, "http://localhost:8008")["elapsed_seconds"], 100.)

    def mocked_run(self, store, job, directory, fail_timing=False):
        output = directory / "rendered"
        output.mkdir()
        (output / "video.mp4").write_bytes(b"local test video")
        (output / "poster.jpg").write_bytes(b"local test poster")
        (output / "replay").mkdir()
        (output / "replay/index.html").write_text("<html>test replay</html>")
        processing = ModuleType("rig_pipeline.processing")
        processing.prepare = lambda *args: {}
        processing.publish_and_render = lambda *args: {"video_path": output / "video.mp4", "poster_path": output / "poster.jpg", "replay_dir": output / "replay"}
        providers = ModuleType("rig_pipeline.providers")
        providers.build_world = lambda *args, **kwargs: {}
        original_finish = store.finish

        def checked_finish(*args, **kwargs):
            self.assertTrue((directory / "artifacts/timings.json").is_file())
            return original_finish(*args, **kwargs)

        with patch.dict(sys.modules, {"rig_pipeline.processing": processing, "rig_pipeline.providers": providers}), \
             patch.object(worker.subprocess, "run", return_value=SimpleNamespace(stdout=json.dumps({"format": {"duration": "6"}, "streams": [{"width": 960, "height": 540}]}))), \
             patch.object(store, "finish", side_effect=checked_finish):
            if fail_timing:
                with patch.object(worker, "atomic_json", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        worker.run_job(self.settings, store, job)
            else:
                worker.run_job(self.settings, store, job)

    def test_success_published_only_after_timing_artifact_exists(self):
        store, _, directory = self.fixture()
        from rig_pipeline.credentials import JobCredentials
        JobCredentials(self.root).save(directory, "test-success-secret")
        job = store.claim()
        self.mocked_run(store, job, directory)
        self.assertFalse((directory / "worldlabs.credential").exists())
        state = store.get("test-job")
        timing = json.loads((directory / "artifacts/timings.json").read_text())
        self.assertEqual(state["status"], "succeeded")
        self.assertEqual(timing["finished_at"], state["finished_at"])
        self.assertEqual(timing["stages"], state["stages"])
        self.assertEqual(state["review"]["status"], "pending")

    def test_timing_write_failure_never_publishes_success(self):
        store, _, directory = self.fixture()
        job = store.claim()
        self.mocked_run(store, job, directory, fail_timing=True)
        self.assertEqual(store.get("test-job")["status"], "running")
        store.recover()
        self.assertEqual(store.get("test-job")["status"], "interrupted")

    def test_worker_remains_alive_when_preflight_is_not_ready(self):
        package = Path(__file__).resolve().parents[1]
        script = """
import sys, types
for name in ('rig_pipeline.processing', 'rig_pipeline.providers'):
    module = types.ModuleType(name)
    module.preflight = lambda *args: {'checks':[{'name':'test dependency','ok':False,'detail':'not installed'}]}
    sys.modules[name] = module
from rig_pipeline.worker import main
raise SystemExit(main())
"""
        env = dict(os.environ, PYTHONPATH=str(package), RIG_PROJECT_ROOT=str(self.root), RIG_PIPELINE_DATA=str(self.root))
        process = subprocess.Popen([sys.executable, "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 5
            while not (self.root / "preflight.json").exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertIsNone(process.poll())
            self.assertFalse(json.loads((self.root / "preflight.json").read_text())["ready"])
            self.assertTrue(Store(self.root).alive())
        finally:
            process.terminate()
            process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0)
        self.assertFalse(Store(self.root).alive())

    def test_public_errors_redact_quoted_secrets_and_signed_urls(self):
        message = worker.safe_message('{"api_key":"private-key", "token": "private token with spaces"} https://assets.example/x?sig=private-signature')
        self.assertNotIn("private", message)
        self.assertIn("[redacted]", message)
        self.assertIn("[service URL]", message)

    def test_launcher_honors_loopback_api_port(self):
        path = Path(__file__).resolve().parents[1] / "start.py"
        spec = importlib.util.spec_from_file_location("rig_pipeline_launcher", path)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        self.assertEqual(launcher.local_api_endpoint("http://127.0.0.1:8018"), ("127.0.0.1", 8018))
        self.assertEqual(launcher.local_api_endpoint("http://[::1]:8018"), ("::1", 8018))
        for value in ("https://localhost:8008", "http://outside.example:8008", "http://localhost:8008/prefix"):
            with self.assertRaises(ValueError):
                launcher.local_api_endpoint(value)


class ProgressivePublicationTests(unittest.TestCase):
    setUp = PipelineRecoveryTests.setUp
    fixture = PipelineRecoveryTests.fixture

    def setup_job(self):
        store, _, directory = self.fixture()
        store.mutate("test-job", lambda job: job["options"].update(quality="hybrid", traffic="fitted_meshes"))
        prepared = directory / "prepared.json"
        prepared.write_text("{}")
        traffic = directory / "traffic.json"
        traffic.write_text('{"actors":[{"id":"observed-car"}]}')
        return store, store.claim(), directory, prepared, traffic

    @contextmanager
    def backend(self, prepared, traffic_fn, provider_fn, publish_fn, probe=None):
        processing = ModuleType("rig_pipeline.processing")
        processing.prepare = lambda *args: prepared
        processing.prepare_traffic = traffic_fn
        processing.publish_and_render = publish_fn
        providers = ModuleType("rig_pipeline.providers")
        providers.build_world = provider_fn
        if probe is None:
            probe = lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps({"format": {"duration": "6"}, "streams": [{"width": 960, "height": 540}]}))
        with patch.dict(sys.modules, {"rig_pipeline.processing": processing, "rig_pipeline.providers": providers}), \
             patch.object(worker.subprocess, "run", side_effect=probe):
            yield

    def publisher(self, directory, calls, invalid_preview=False):
        def publish(job_dir, prepared, world, options, emit):
            name = options.get("publication_name", "final")
            traffic = json.loads(Path(options["traffic_manifest"]).read_text())
            self.assertEqual(traffic["actors"][0]["id"], "observed-car")
            calls.append(name)
            target = directory / "rendered" / name
            (target / "replay").mkdir(parents=True, exist_ok=True)
            (target / "replay/index.html").write_text(f"<html>{name} with traffic</html>")
            (target / "video.mp4").write_bytes(b"" if invalid_preview and name == "preview" else name.encode())
            (target / "poster.jpg").write_bytes(name.encode())
            return {"video_path": target / "video.mp4", "poster_path": target / "poster.jpg", "replay_dir": target / "replay", "moving_actor_count": 2, "traffic_actor_count": 1}
        return publish

    def test_traffic_overlaps_provider_and_preview_waits_for_verified_publication(self):
        store, job, directory, prepared, traffic = self.setup_job()
        traffic_started, release_traffic, preview_requested = (threading.Event() for _ in range(3))
        published = []

        def traffic_work(*args):
            traffic_started.set()
            if not release_traffic.wait(3):
                raise RuntimeError("Traffic fixture was never released")
            return traffic

        def provider(*args, on_preview, **kwargs):
            self.assertTrue(traffic_started.wait(2))
            self.assertFalse(release_traffic.is_set(), "Provider waited for traffic rather than overlapping it")
            preview_requested.set()
            on_preview({"field": "draft"})
            state = store.get(job["id"])
            self.assertEqual(state["status"], "running")
            self.assertEqual(state["review"]["status"], "pending")
            self.assertTrue(state["preview"]["ready_at"])
            for name in ("video.mp4", "poster.jpg", "replay/index.html", "timings.json"):
                self.assertGreater((directory / "artifacts/preview" / name).stat().st_size, 0)
            return {"field": "refined"}

        with self.backend(prepared, traffic_work, provider, self.publisher(directory, published)), ThreadPoolExecutor(max_workers=1) as runner:
            future = runner.submit(worker.run_job, self.settings, store, job)
            try:
                self.assertTrue(preview_requested.wait(2))
                self.assertEqual(published, [])
                public = store.public(store.get(job["id"]), "http://localhost:8008")
                self.assertEqual(public["preview_artifacts"], {})
                self.assertEqual(public["artifacts"], {})
            finally:
                release_traffic.set()
            future.result(timeout=3)
        self.assertEqual(published, ["preview", "final"])
        self.assertEqual((directory / "artifacts/preview/video.mp4").read_bytes(), b"preview")
        self.assertEqual((directory / "artifacts/video.mp4").read_bytes(), b"final")
        state = store.get(job["id"])
        self.assertEqual(state["status"], "succeeded")
        self.assertEqual(state["review"]["status"], "pending")
        self.assertEqual(state["preview"]["summary"]["traffic_actor_count"], 1)

    def test_invalid_preview_file_never_creates_readiness_or_final_approval(self):
        store, job, directory, prepared, traffic = self.setup_job()
        def provider(*args, on_preview, **kwargs):
            on_preview({"field": "draft"})
            self.fail("Invalid preview was accepted")
        with self.backend(prepared, lambda *args: traffic, provider, self.publisher(directory, [], invalid_preview=True)):
            with self.assertRaisesRegex(ValueError, "Missing rendered video"):
                worker.run_job(self.settings, store, job)
        state = store.get(job["id"])
        self.assertFalse(state.get("preview", {}).get("ready_at"))
        self.assertEqual(state["review"]["status"], "pending")
        self.assertEqual(store.public(state, "http://localhost:8008")["preview_artifacts"], {})

    def test_preview_requires_matching_video_duration_not_only_existing_files(self):
        store, job, directory, prepared, traffic = self.setup_job()
        def provider(*args, on_preview, **kwargs):
            on_preview({"field": "draft"})
            self.fail("A video with the wrong duration was accepted")
        def wrong_duration(*args, **kwargs):
            self.assertFalse(store.get(job["id"]).get("preview"))
            return SimpleNamespace(stdout=json.dumps({"format": {"duration": "1"}, "streams": [{"width": 960, "height": 540}]}))
        with self.backend(prepared, lambda *args: traffic, provider, self.publisher(directory, []), probe=wrong_duration):
            with self.assertRaisesRegex(ValueError, "video duration"):
                worker.run_job(self.settings, store, job)
        state = store.get(job["id"])
        self.assertTrue((directory / "artifacts/preview/video.mp4").is_file())
        self.assertFalse(state.get("preview", {}).get("ready_at"))
        with TestClient(create_app(self.settings)) as client:
            self.assertEqual(client.get("/jobs/test-job/preview/artifacts/video.mp4").status_code, 409)
        self.assertEqual(state["review"]["status"], "pending")

    def test_refinement_failure_keeps_preview_and_retry_never_overwrites_it(self):
        store, job, directory, prepared, traffic = self.setup_job()
        published = []
        fail_refinement = True
        def provider(*args, on_preview, **kwargs):
            on_preview({"field": "draft"})
            if fail_refinement:
                raise RuntimeError("Refinement unavailable")
            return {"field": "refined"}
        with self.backend(prepared, lambda *args: traffic, provider, self.publisher(directory, published)):
            with self.assertRaisesRegex(RuntimeError, "Refinement unavailable"):
                worker.run_job(self.settings, store, job)
            # The worker's exception boundary records this failure after run_job.
            store.finish(job["id"], "failed", error="Refinement unavailable")
            preview = directory / "artifacts/preview"
            before = {str(p.relative_to(preview)): p.read_bytes() for p in preview.rglob("*") if p.is_file()}
            ready_at = store.get(job["id"])["preview"]["ready_at"]
            with TestClient(create_app(self.settings)) as client:
                self.assertEqual(client.get("/jobs/test-job/preview/artifacts/video.mp4").content, b"preview")
                self.assertEqual(client.get("/jobs/test-job/artifacts/video.mp4").status_code, 409)
                self.assertEqual(client.post("/jobs/test-job/review", json={"decision": "approved"}).status_code, 409)
            self.assertEqual(store.get(job["id"])["review"]["status"], "pending")
            fail_refinement = False
            store.retry(job["id"])
            worker.run_job(self.settings, store, store.claim())
        after = {str(p.relative_to(preview)): p.read_bytes() for p in preview.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(store.get(job["id"])["preview"]["ready_at"], ready_at)
        self.assertEqual(published, ["preview", "final"])
        self.assertEqual(store.get(job["id"])["review"]["status"], "pending")

    def test_provider_failure_signals_and_joins_concurrent_traffic(self):
        store, job, directory, prepared, traffic = self.setup_job()
        started, cancelled = threading.Event(), threading.Event()
        def traffic_work(job_dir, prepared, options, emit):
            started.set()
            if options["cancel_event"].wait(2):
                cancelled.set()
                return traffic
            raise RuntimeError("Cancellation did not reach traffic work")
        def provider(*args, **kwargs):
            self.assertTrue(started.wait(2))
            raise RuntimeError("Provider unavailable")
        published = []
        with self.backend(prepared, traffic_work, provider, self.publisher(directory, published)):
            with self.assertRaisesRegex(RuntimeError, "Provider unavailable"):
                worker.run_job(self.settings, store, job)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(published, [])
        self.assertFalse(store.get(job["id"]).get("preview"))


if __name__ == "__main__":
    unittest.main()
