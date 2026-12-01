from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from rig_pipeline.api import create_app
from rig_pipeline.config import ROLES, Settings


class APIJobsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "preflight.json").write_text(json.dumps({"ready": True, "checks": []}))
        self.app = create_app(Settings(self.root, self.root, max_file_bytes=100))
        self.client = TestClient(self.app)
        self.store = self.app.state.store

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def submit(self, key="test-key-001", duplicate=False, content=None):
        return self.client.post("/jobs", files={r: (r + ".mp4", content or (b"same" if duplicate else r.encode()), "video/mp4") for r in ROLES}, headers={"Idempotency-Key": key})

    def test_idempotency_and_conflicting_options(self):
        first = self.submit().json()
        self.assertEqual(self.submit().json()["id"], first["id"])
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(len(list((self.root / "jobs").iterdir())), 1)
        result = self.client.post("/jobs", files={r: (r + ".mp4", (r + "changed").encode()) for r in ROLES}, headers={"Idempotency-Key": "test-key-001"})
        self.assertEqual(result.status_code, 409)

    def test_duplicates_and_size_are_rejected_without_jobs(self):
        self.assertEqual(self.submit(duplicate=True).status_code, 422)
        self.assertEqual(self.submit(content=b"a" * 101).status_code, 413)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(list((self.root / "jobs").iterdir()), [])

    def test_idempotent_upload_keeps_historical_r9_across_default_promotion(self):
        from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE
        with patch('rig_pipeline.recipes.CURRENT_STREET_RECIPE', EXPOSURE_STREET_RECIPE), patch('rig_pipeline.recipes.CURRENT_RECIPE_VERSION', 'tesla-atlas-traffic-v4'):
            first = self.submit().json()
        original = self.store.get(first['id'])
        # Pin the old omitted-recipe fingerprint independently of the API code:
        # default promotion must neither add a recipe nor a version to it.
        expected_fingerprint = hashlib.sha256(json.dumps({
            'inputs': {role: hashlib.sha256(role.encode()).hexdigest() for role in ROLES},
            'options': {'duration_seconds': 24, 'offset_seconds': 4,
                        'quality': 'hybrid', 'traffic': 'fitted_meshes'},
        }, sort_keys=True).encode()).hexdigest()
        with self.store.connect() as connection:
            self.assertEqual(connection.execute('SELECT fingerprint FROM jobs WHERE id=?', (first['id'],)).fetchone()[0], expected_fingerprint)
        repeated = self.submit().json()
        fresh = self.submit(key='fresh-key-002').json()
        self.assertEqual(repeated['id'], first['id'])
        self.assertEqual(self.store.get(first['id']), original)
        self.assertEqual(self.store.get(fresh['id'])['options']['street_recipe'], COMPOSITE_STREET_RECIPE)
        self.assertEqual(self.store.get(fresh['id'])['recipe_version'], 'tesla-atlas-traffic-v6')
        self.assertEqual(len(self.store.list()), 2)
        self.assertEqual(len(list((self.root / 'jobs').iterdir())), 2)

    def test_explicit_recipe_is_persisted_and_part_of_idempotency(self):
        from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE
        def upload(key, recipe=None):
            return self.client.post('/jobs', files={r: (r+'.mp4', r.encode(), 'video/mp4') for r in ROLES},
                data={} if recipe is None else {'recipe': recipe}, headers={'Idempotency-Key': key})
        omitted = upload('recipe-omitted').json()
        self.assertNotIn('recipe', self.store.get(omitted['id'])['options'])
        self.assertEqual(self.store.get(omitted['id'])['options']['street_recipe'], COMPOSITE_STREET_RECIPE)
        explicit = upload('recipe-explicit', 'standard').json()
        self.assertEqual(self.store.get(explicit['id'])['options']['street_recipe'], EXPOSURE_STREET_RECIPE)
        refined = upload('recipe-refined', 'ultra').json()
        self.assertEqual(self.store.get(refined['id'])['options']['street_recipe'], COMPOSITE_STREET_RECIPE)
        self.assertEqual(self.store.get(refined['id'])['options']['recipe'], 'ultra')
        self.assertEqual(upload('recipe-refined', 'ultra').json()['id'], refined['id'])
        self.assertEqual(upload('recipe-refined', 'standard').status_code, 409)
        self.assertEqual(upload('recipe-omitted', 'ultra').status_code, 409)
        self.assertEqual(upload('recipe-omitted', 'standard').status_code, 409)
        for retired in ('r9', 'r9_standard', 'r9_ultra', 'r9_refined', 'r9_spatial', 'arbitrary-provider'):
            self.assertEqual(upload('retired-'+retired, retired).status_code, 422)

    def test_explicit_recipes_do_not_follow_a_later_default_change(self):
        from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE
        aliases = {'standard': EXPOSURE_STREET_RECIPE,
                   'ultra': COMPOSITE_STREET_RECIPE}
        with patch('rig_pipeline.recipes.CURRENT_STREET_RECIPE', 'future-recipe'):
            for alias, recipe in aliases.items():
                with self.subTest(recipe=alias):
                    response = self.client.post('/jobs', files={r: (r+'.mp4', r.encode()) for r in ROLES},
                        data={'recipe': alias}, headers={'Idempotency-Key': 'pinned-'+alias+'-recipe'})
                    self.assertEqual(response.status_code, 202)
                    self.assertEqual(self.store.get(response.json()['id'])['options']['street_recipe'], recipe)

    def test_refined_recipe_accepts_both_quality_modes_without_reinterpreting_retry(self):
        from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE
        def upload(quality):
            return self.client.post('/jobs', files={r: (r+'.mp4', r.encode()) for r in ROLES},
                data={'recipe': 'ultra', 'quality': quality}, headers={'Idempotency-Key': 'refined-quality-'+quality})
        for quality in ('hybrid', 'fast'):
            with self.subTest(quality=quality):
                response = upload(quality)
                self.assertEqual(response.status_code, 202)
                saved = self.store.get(response.json()['id'])
                self.assertEqual(saved['options']['quality'], quality)
                self.assertEqual(saved['options']['street_recipe'], COMPOSITE_STREET_RECIPE)
                with patch('rig_pipeline.recipes.CURRENT_STREET_RECIPE', 'future-recipe'), patch('rig_pipeline.recipes.CURRENT_RECIPE_VERSION', 'future-version'):
                    self.assertEqual(upload(quality).json()['id'], saved['id'])
                self.assertEqual(self.store.get(saved['id']), saved)

    def test_queue_survives_restart_and_review_is_explicit(self):
        job_id = self.submit().json()["id"]
        from rig_pipeline.store import Store
        restarted = Store(self.root)
        self.assertEqual(restarted.claim()["id"], job_id)
        self.assertIsNone(restarted.claim())
        self.assertEqual(self.client.post(f"/jobs/{job_id}/review", json={"decision": "approved"}).status_code, 409)
        restarted.finish(job_id, "succeeded", result={"warnings": []})
        state = self.client.get(f"/jobs/{job_id}").json()
        self.assertEqual(state["review"]["status"], "pending")
        self.assertNotIn("inputs", state)
        self.assertNotIn("result", state)
        reviewed = self.client.post(f"/jobs/{job_id}/review", json={"decision": "approved", "note": "Looks good"})
        self.assertEqual(reviewed.json()["review"]["status"], "approved")

    def test_interrupted_recovery_resumes_same_job(self):
        job_id = self.submit().json()["id"]
        self.store.claim()
        self.store.stage(job_id, "provider_generation")
        self.store.recover()
        state = self.store.get(job_id)
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["stages"][-1]["status"], "interrupted")
        self.assertEqual(self.client.post(f"/jobs/{job_id}/retry").status_code, 202)
        self.assertEqual(self.store.claim()["id"], job_id)
        self.assertEqual(self.client.post(f"/jobs/{job_id}/retry").status_code, 409)

    def test_artifact_whitelist_and_symlink_escape(self):
        job_id = self.submit().json()["id"]
        directory = self.root / "jobs" / job_id
        (directory / "artifacts/replay").mkdir(parents=True)
        (directory / "private.json").write_text('{"token":"private"}')
        (directory / "artifacts/replay/escape.json").symlink_to(directory / "private.json")
        (directory / "artifacts/video.mp4").write_bytes(b"0123456789")
        self.store.finish(job_id, "succeeded", result={})
        self.assertEqual(self.client.get(f"/jobs/{job_id}/replay/escape.json").status_code, 404)
        self.assertEqual(self.client.get(f"/jobs/{job_id}/artifacts/submission.json").status_code, 404)
        response = self.client.get(f"/jobs/{job_id}/artifacts/video.mp4", headers={"Range": "bytes=2-5"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b"2345")

    def test_cross_origin_post_blocked(self):
        response = self.client.post("/jobs/no-such-job/retry", headers={"Origin": "https://external.example"})
        self.assertEqual(response.status_code, 403)

    def test_new_jobs_preserve_quality_and_traffic_in_idempotency(self):
        first = self.submit().json()
        self.assertEqual(first["options"]["quality"], "hybrid")
        self.assertEqual(first["options"]["traffic"], "fitted_meshes")
        files = {r: (r + ".mp4", r.encode()) for r in ROLES}
        response = self.client.post("/jobs", files=files, data={"quality": "fast"},
                                    headers={"Idempotency-Key": "test-key-001"})
        self.assertEqual(response.status_code, 409)
        response = self.client.post("/jobs", files=files, data={"quality": "unknown"},
                                    headers={"Idempotency-Key": "test-key-002"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(len(self.store.list()), 1)

    def test_preview_survives_refinement_failure_without_final_approval(self):
        job_id = self.submit().json()["id"]
        self.store.claim()
        root = self.root / "jobs" / job_id / "artifacts"
        replay = root / "preview/replay"
        replay.mkdir(parents=True)
        (replay / "index.html").write_text("verified preview")
        (root / "preview/video.mp4").write_bytes(b"0123456789")
        (root / "private.json").write_text("private sibling")
        (replay / "escape.json").symlink_to(root / "private.json")
        base = f"/jobs/{job_id}"
        self.assertEqual(self.client.get(base + "/preview/replay/").status_code, 409)
        self.store.publish_preview(job_id, {"elapsed_seconds": 120, "summary": {"traffic_actor_count": 3}})
        self.store.finish(job_id, "failed", error="Refinement interrupted")
        public = self.client.get(base).json()
        self.assertEqual(public["artifacts"], {})
        self.assertTrue(public["preview_artifacts"]["replay_url"].endswith("/preview/replay/"))
        self.assertEqual(self.client.get(base + "/preview/replay/").text, "verified preview")
        self.assertEqual(self.client.get(base + "/preview/replay/%2e%2e/%2e%2e/private.json").status_code, 404)
        self.assertEqual(self.client.get(base + "/preview/replay/escape.json").status_code, 404)
        self.assertEqual(self.client.get(base + "/preview/artifacts/video.mp4", headers={"Range": "bytes=2-5"}).content, b"2345")
        self.assertEqual(self.client.post(base + "/review", json={"decision": "approved"}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
