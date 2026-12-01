"""Expiring, read-only capabilities for a single job's published assets.

Vercel's external rewrite serves these on the web app's origin, preserving
iframe controls without routing large files through a serverless function.
"""

import base64
import hashlib
import hmac
import json
import time

from fastapi import HTTPException


class AssetAccess:
    def __init__(self, key: str):
        if len(key) < 32:
            raise ValueError("RIG_ASSET_SIGNING_KEY must contain at least 32 characters.")
        self.key = key.encode()

    def issue(self, job_id: str, owner_id: str) -> str:
        # Stable throughout each hour: polling must not reload the iframe.
        payload = {"job": job_id, "owner": owner_id, "exp": (int(time.time()) // 3600 + 2) * 3600}
        body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        signature = hmac.new(self.key, body.encode(), hashlib.sha256).hexdigest()
        return body + "." + signature

    def verify(self, token: str, job_id: str) -> str:
        try:
            if len(token) > 2048:
                raise ValueError()
            body, signature = token.split(".")
            expected = hmac.new(self.key, body.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError()
            claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            if claims["job"] != job_id or claims["exp"] <= time.time() or not claims["owner"]:
                raise ValueError()
            return claims["owner"]
        except (ValueError, KeyError, TypeError):
            raise HTTPException(
                403, "This private asset link has expired or is invalid. Refresh the world page."
            ) from None
