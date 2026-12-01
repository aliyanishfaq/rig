"""Hosted uploads and private assets preserve the same ownership boundary."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from fastapi import HTTPException
from rig_pipeline.api import create_app
from rig_pipeline.asset_access import AssetAccess
from rig_pipeline.config import Settings, ROLES


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "preflight.json").write_text('{"ready":true}')
        self.key = "test-signing-key-with-at-least-32-characters"
        with patch.dict(
            os.environ,
            {
                "RIG_AUTH_MODE": "email",
                "RIG_SITE_URL": "https://rig.example",
                "RIG_ASSET_SIGNING_KEY": self.key,
                "SUPABASE_URL": "https://auth.example",
                "SUPABASE_PUBLISHABLE_KEY": "public-test",
            },
        ):
            self.app = create_app(Settings(self.root, self.root, "https://pipeline.fly.dev"))

        async def owner(verifier, value):
            if value != "Bearer verified-user":
                raise HTTPException(401, "Sign in")
            return "owner-a"

        self.auth = patch("rig_pipeline.auth.SessionVerifier.owner", owner)
        self.auth.start()
        self.addCleanup(self.auth.stop)
        self.cloud = patch("rig_pipeline.worlds.Worlds.ensure", return_value={})
        self.cloud.start()
        self.addCleanup(self.cloud.stop)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def upload(self, origin="https://rig.example"):
        return self.client.post(
            "/jobs",
            headers={"Origin": origin, "Authorization": "Bearer verified-user", "Idempotency-Key": "hosted-upload-001"},
            data={"recipe": "standard", "worldlabs_api_key": "test-personal-key"},
            files={r: (r + ".mp4", r.encode()) for r in ROLES},
        )

    def test_preflight_and_authenticated_direct_upload(self):
        result = self.client.options(
            "/jobs",
            headers={
                "Origin": "https://rig.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,idempotency-key",
            },
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["access-control-allow-origin"], "https://rig.example")
        self.assertEqual(self.upload("https://foreign.example").status_code, 403)
        response = self.upload()
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["options"]["recipe"], "standard")
        self.assertNotIn("test-personal-key", response.text)

    def test_asset_ticket_is_read_only_scoped_expiring_and_keeps_range_support(self):
        job = self.upload().json()
        job_id = job["id"]
        directory = self.root / "jobs" / job_id / "artifacts"
        directory.mkdir()
        (directory / "video.mp4").write_bytes(b"12345678")
        (directory / "replay").mkdir()
        (directory / "replay/index.html").write_text("replay")
        self.app.state.store.finish(job_id, "succeeded", result={})
        value = self.client.get("/jobs/" + job_id, headers={"Authorization": "Bearer verified-user"}).json()
        url = value["artifacts"]["video_url"].replace("https://pipeline.fly.dev", "")
        response = self.client.get(url, headers={"Range": "bytes=0-3"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b"1234")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertEqual(self.client.head(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(self.client.get(url.replace(job_id, "0" * 32)).status_code, 403)
        self.assertEqual(self.client.get(url.replace("video.mp4", "submission.json")).status_code, 404)
        self.assertEqual(self.client.get(url.split("/artifacts/")[0]).status_code, 404)
        with patch("rig_pipeline.asset_access.time.time", return_value=10**12):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.app.state.store.mutate(job_id, lambda j: j.update(owner_id="someone-else"))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_remote_local_mode_is_rejected(self):
        with patch.dict(os.environ, {"RIG_AUTH_MODE": "local"}), self.assertRaises(ValueError):
            create_app(Settings(self.root, self.root, "https://pipeline.fly.dev"))

    def test_ticket_stable_for_status_polling_and_rejects_tampering(self):
        signer = AssetAccess(self.key)
        with patch("rig_pipeline.asset_access.time.time", return_value=120):
            token = signer.issue("a", "owner")
            self.assertEqual(token, signer.issue("a", "owner"))
            self.assertEqual(signer.verify(token, "a"), "owner")
            with self.assertRaises(HTTPException):
                signer.verify(token + "x", "a")
