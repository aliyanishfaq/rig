"""Supabase world ownership and publication. Calls use user sessions, never admin keys."""

import os
import httpx
from fastapi import HTTPException


class Worlds:
    def __init__(self):
        self.url = os.environ.get("SUPABASE_URL", "").rstrip("/")
        self.key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")

    def request(self, method, *, token=None, params=None, body=None):
        if not self.url or not self.key:
            raise HTTPException(503, "World sharing is not configured.")
        headers = {"apikey": self.key, "Prefer": "return=representation"}
        if token:
            headers["Authorization"] = token
        try:
            response = httpx.request(
                method, self.url + "/rest/v1/rig_worlds", headers=headers, params=params, json=body, timeout=15
            )
            if response.status_code in (401, 403):
                raise HTTPException(401, "Your session expired. Sign in again.")
            if not response.is_success:
                raise HTTPException(503, "World sharing is temporarily unavailable. Try again.")
            return response.json()
        except httpx.HTTPError:
            raise HTTPException(503, "World sharing is temporarily unavailable. Try again.") from None

    def get(self, job_id, token=None, public=False):
        params = {"id": "eq." + job_id, "select": "*", "limit": "1"}
        if public:
            params["published"] = "eq.true"
        rows = self.request("GET", token=token, params=params)
        return rows[0] if rows else None

    def ensure(self, job, token):
        row = self.get(job["id"], token)
        if row:
            return row
        return self.request(
            "POST",
            token=token,
            body={
                "id": job["id"],
                "owner_id": job["owner_id"],
                "title": "World · " + job["created_at"][:10],
                "created_at": job["created_at"],
            },
        )[0]

    def publish(self, job_id, token, title, creator_name, published):
        from .store import now

        rows = self.request(
            "PATCH",
            token=token,
            params={"id": "eq." + job_id},
            body={
                "title": title,
                "creator_name": creator_name,
                "published": published,
                "published_at": now() if published else None,
            },
        )
        if not rows:
            raise HTTPException(404, "World not found.")
        return rows[0]

    def feed(self, offset=0):
        return self.request(
            "GET",
            params={
                "published": "eq.true",
                "select": "*",
                "order": "published_at.desc,id.asc",
                "limit": "24",
                "offset": str(offset),
            },
        )
