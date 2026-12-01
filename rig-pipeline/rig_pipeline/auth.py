"""Verify Supabase sessions server-side; never trust a caller-supplied user ID."""

from __future__ import annotations
import os
from uuid import UUID
import httpx
from fastapi import HTTPException


class SessionVerifier:
    def __init__(self):
        self.mode = os.environ.get("RIG_AUTH_MODE", "local")
        if self.mode not in {"local", "google", "email"}:
            raise RuntimeError("RIG_AUTH_MODE must be local, email, or google.")
        self.url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        self.key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
        if self.mode != "local" and (not self.url.startswith("https://") or not self.key):
            raise RuntimeError("Authentication requires SUPABASE_URL (HTTPS) and SUPABASE_PUBLISHABLE_KEY.")

    async def owner(self, authorization: str | None):
        if self.mode == "local":
            return None
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Sign in to continue.")
        # Supabase Auth validates signature, issuer, audience and expiration.
        # Do not decode unverified JWT claims or accept an X-User-ID header.
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(
                    self.url + "/auth/v1/user",
                    headers={
                        "apikey": self.key,
                        "Authorization": authorization,
                    },
                )
            if response.status_code in (401, 403):
                raise HTTPException(401, "Your session expired. Sign in again.")
            if response.status_code != 200:
                raise HTTPException(503, "Sign-in verification is temporarily unavailable.")
            user = response.json()
            owner = str(UUID(user["id"]))
            # Provider comes from server-managed app metadata, not user_metadata.
            if (
                user.get("is_anonymous")
                or (self.mode == "google" and "google" not in user.get("app_metadata", {}).get("providers", []))
                or (self.mode == "email" and not user.get("email_confirmed_at"))
            ):
                raise HTTPException(403, "A verified account is required.")
            return owner
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(503, "Sign-in verification is temporarily unavailable.") from exc
