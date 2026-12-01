"""No network or paid requests: exercise credential isolation at queue boundaries."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from rig_pipeline.api import create_app
from rig_pipeline.config import Settings, ROLES
from rig_pipeline.credentials import JobCredentials, CredentialError, key_for_provider


class PersonalKeyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "preflight.json").write_text('{"ready":true}')
        self.app = create_app(Settings(self.root, self.root))
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def submit(self, identity, secret):
        return self.client.post(
            "/jobs",
            headers={"Idempotency-Key": identity},
            data={"worldlabs_api_key": secret},
            files={r: (r + ".mp4", r.encode()) for r in ROLES},
        )

    def test_queue_encrypts_and_nested_branches_resolve_only_their_own_key(self):
        secrets = ["personal-alice-key", "personal-bob-key"]
        jobs = [self.submit("personal-" + str(i), secret).json() for i, secret in enumerate(secrets)]
        directories = [self.root / "jobs" / j["id"] for j in jobs]
        with ThreadPoolExecutor(2) as pool:
            resolved = list(pool.map(key_for_provider, [d / "distance/provider-private" for d in directories]))
        self.assertEqual(resolved, secrets)
        for directory, secret in zip(directories, secrets):
            self.assertNotIn(secret, (directory / "submission.json").read_text())
            self.assertNotIn(secret.encode(), (directory / "worldlabs.credential").read_bytes())
            self.assertEqual((directory / "worldlabs.credential").stat().st_mode & 0o777, 0o600)
            self.assertNotIn(secret, self.client.get("/jobs").text)
            for filename in ("worldlabs.credential", "submission.json"):
                self.assertEqual(self.client.get(f"/jobs/{directory.name}/artifacts/{filename}").status_code, 404)
        self.assertEqual(self.submit("personal-0", secrets[0]).json()["id"], jobs[0]["id"])
        self.assertEqual(len(list((self.root / "jobs").iterdir())), 2)

    def test_missing_or_swapped_credential_never_falls_back(self):
        a = self.submit("missing-secret", "alice-test-key").json()
        b = self.submit("swapped-secret", "bob-test-key").json()
        da, db = [self.root / "jobs" / j["id"] for j in (a, b)]
        (db / "worldlabs.credential").write_bytes((da / "worldlabs.credential").read_bytes())
        with self.assertRaises(CredentialError):
            key_for_provider(db / "r9-base/provider-private")
        JobCredentials(self.root).delete(da)
        with patch.dict(os.environ, {"WLT_API_KEY": "operator-must-not-be-used"}):
            with self.assertRaises(CredentialError):
                key_for_provider(da / "provider-private")

    def test_bad_input_is_not_echoed_or_saved(self):
        secret = "secret with spaces"
        response = self.submit("bad-credential", secret)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(secret, response.text)
        self.assertEqual(list((self.root / "jobs").iterdir()), [])
