"""Personal credentials reach CLI subprocesses without cross-job leakage."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rig_pipeline.credentials import JobCredentials
from rig_pipeline.providers.client import AtlasClient


class PersonalClientTests(unittest.TestCase):
    def test_parallel_clients_override_operator_key_and_redact_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            executable = root / "worldlabs"
            executable.touch()
            directories = []
            for name in ("alice", "bob"):
                directory = root / "jobs" / name
                directory.mkdir(parents=True)
                (directory / "submission.json").write_text(json.dumps({"credential_source": "personal"}))
                JobCredentials(root).save(directory, name + "-personal-key")
                directories.append(directory / "distance/provider-private")
            with (
                patch.dict(
                    os.environ,
                    {
                        "WORLDLABS_CLI": str(executable),
                        "WLT_API_KEY": "operator-key",
                        "WORLDLABS_API_KEY": "operator-alias",
                    },
                ),
                patch("rig_pipeline.providers.client.schema_document", return_value={}),
            ):
                with ThreadPoolExecutor(2) as pool:
                    clients = list(pool.map(lambda directory: AtlasClient(directory, lambda *args: None), directories))
                self.assertEqual(os.environ["WLT_API_KEY"], "operator-key")
                for client, name in zip(clients, ("alice", "bob")):
                    secret = name + "-personal-key"
                    self.assertEqual(client.environment["WLT_API_KEY"], secret)
                    self.assertNotIn("WORLDLABS_API_KEY", client.environment)
                    response = SimpleNamespace(returncode=0, stdout='{"id":"ok"}', stderr=secret)
                    with patch("rig_pipeline.providers.client.subprocess.run", return_value=response) as run:
                        self.assertEqual(client.cli("test", ["operations", "get", "op"]), {"id": "ok"})
                        self.assertEqual(run.call_args.kwargs["env"]["WLT_API_KEY"], secret)
                        self.assertNotIn(secret, str(run.call_args.args))
                    for log in (client.directory / "logs").iterdir():
                        self.assertNotIn(secret, log.read_text())
