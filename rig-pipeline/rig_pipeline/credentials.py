"""Encrypted, job-scoped World Labs credentials for durable queue execution.

The deployment encryption key is separate from job data. No credentials enter
job options, manifests, request identities or the process-wide environment.
"""

from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class CredentialError(ValueError):
    """Safe to display without including secret material."""


def validate_key(value: str) -> str:
    key = value.strip()
    if not 8 <= len(key) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise CredentialError("Enter a valid World Labs API key without spaces.")
    return key


class JobCredentials:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir)

    def _cipher(self, *, create: bool = False) -> Fernet:
        configured = os.environ.get("RIG_CREDENTIAL_ENCRYPTION_KEY")
        if configured:
            return Fernet(configured.encode())
        path = self.root / ".credential-key"
        if create:
            # Serialize initialization across API processes; never overwrite a key.
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, "r+b") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                if not stream.read():
                    stream.write(Fernet.generate_key())
                    stream.flush()
                    os.fsync(stream.fileno())
        try:
            return Fernet(path.read_bytes())
        except (OSError, ValueError):
            raise CredentialError(
                "The job credential cannot be unlocked. Restore the deployment encryption key."
            ) from None

    def save(self, directory: Path, key: str) -> None:
        payload = json.dumps({"job": directory.name, "key": validate_key(key)}).encode()
        encrypted = self._cipher(create=True).encrypt(payload)
        path = directory / "worldlabs.credential"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(encrypted)

    def load(self, directory: Path) -> str:
        try:
            payload = json.loads(self._cipher().decrypt((directory / "worldlabs.credential").read_bytes()))
            if payload["job"] != directory.name:
                raise ValueError()
            return validate_key(payload["key"])
        except (OSError, InvalidToken, KeyError, ValueError):
            raise CredentialError(
                "The saved World Labs credential is unavailable. Restore this job's credential and encryption key before retrying."
            ) from None

    def delete(self, directory: Path) -> None:
        (directory / "worldlabs.credential").unlink(missing_ok=True)


def key_for_provider(directory: Path) -> str | None:
    """Resolve the enclosing accepted job, including nested Ultra branches.

    An accepted personal-key job must never fall back to the operator's account.
    Research callers without an accepted submission use the local server key.
    """
    for parent in Path(directory).resolve().parents:
        submission = parent / "submission.json"
        if submission.is_file():
            job = json.loads(submission.read_text())
            if job.get("credential_source") == "personal":
                return JobCredentials(parent.parent.parent).load(parent)
            return None
    return None
