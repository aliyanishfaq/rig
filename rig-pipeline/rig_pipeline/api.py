from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import uuid

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from .asset_access import AssetAccess
from pydantic import BaseModel, Field
from typing import Literal, Optional

from .config import ROLES, Settings
from .store import Store, now
from . import recipes
from .auth import SessionVerifier
from .worlds import Worlds
from .credentials import JobCredentials, CredentialError, validate_key


class Review(BaseModel):
    decision: Literal["approved", "changes_requested"]
    note: str = Field(default="", max_length=4000)


class Publication(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    creator_name: str = Field(min_length=1, max_length=60)
    published: bool


def create_app(settings=None):
    settings = settings or Settings.from_env()
    settings.initialize()
    store = Store(settings.data_dir)
    verifier = SessionVerifier()
    app_owner_mode = verifier.mode
    site_origin = os.environ.get("RIG_SITE_URL", "").rstrip("/")
    remote = settings.api_url.startswith("https://")
    if remote and (app_owner_mode == "local" or not site_origin.startswith("https://")):
        raise ValueError("Remote Rig requires authenticated mode and an HTTPS RIG_SITE_URL.")
    asset_access = AssetAccess(os.environ.get("RIG_ASSET_SIGNING_KEY", "")) if remote else None
    worlds = Worlds()
    credentials = JobCredentials(settings.data_dir)
    app = FastAPI(title="Rig replay pipeline", version="0.1.0", description="Local six-camera Tesla replay pilot.")
    app.state.store = store
    app.state.settings = settings

    def get(job_id, request):
        job = store.get(job_id)
        if job is None or job.get("owner_id") != request.state.owner_id:
            raise HTTPException(404, "Job not found.")
        return job

    def public(job):
        base = settings.api_url
        if asset_access and job.get("owner_id"):
            base += "/access/" + asset_access.issue(job["id"], job["owner_id"])
        return store.public(job, base)

    def preflight():
        path = settings.data_dir / "preflight.json"
        if path.exists():
            try:
                return json.loads(path.read_text())
            except (ValueError, OSError):
                pass
        return {
            "ready": False,
            "checks": [
                {
                    "name": "Worker preflight",
                    "ok": False,
                    "detail": "Start the pipeline worker to check local dependencies.",
                }
            ],
        }

    @app.middleware("http")
    async def request_limits(request: Request, call_next):
        # The route runs after FastAPI has parsed the multipart body. Capture this
        # boundary here so the upload stage includes transport and parsing.
        expected_auth = request.headers.get("x-rig-auth-mode")
        if expected_auth and expected_auth != app_owner_mode:
            return JSONResponse(status_code=503, content={"detail": "Web and API authentication modes do not match."})
        request.state.owner_id = None
        access = re.fullmatch(
            r"/access/([^/]+)/jobs/([a-f0-9]{32})/(?:preview/)?(?:replay/.*|artifacts/(?:video.mp4|poster.jpg|timings.json))",
            request.url.path,
        )
        if request.url.path.startswith("/access/"):
            if not asset_access or not access or request.method not in {"GET", "HEAD"}:
                return JSONResponse(status_code=404, content={"detail": "Asset not found."})
            try:
                request.state.owner_id = asset_access.verify(access[1], access[2])
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        # Authenticate before parsing multipart uploads, and protect every artifact.
        if request.url.path == "/jobs" or request.url.path.startswith("/jobs/"):
            try:
                request.state.owner_id = await verifier.owner(request.headers.get("authorization"))
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        if request.url.path == "/health" and app_owner_mode != "local":
            try:
                await verifier.owner(request.headers.get("authorization"))
            except HTTPException as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        request.state.upload_started_at = now()
        request.state.upload_started_monotonic = time.monotonic()
        # Reject cross-origin browser writes; this pilot intentionally binds to localhost.
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            if origin and origin not in {settings.api_url, site_origin}:
                return JSONResponse(status_code=403, content={"detail": "Cross-origin writes are not allowed."})
        length = request.headers.get("content-length")
        if length:
            try:
                if int(length) > settings.max_file_bytes * 6 + 1024 * 1024:
                    return JSONResponse(status_code=413, content={"detail": "Upload exceeds the six-file size limit."})
            except ValueError:
                return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length."})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/health/live")
    def live_health():
        # Safe service coordination only; no paths, artifacts or identity data.
        return {
            "status": "ok",
            "auth_mode": app_owner_mode,
            "worker_alive": store.alive(),
            "preflight": {"ready": bool(preflight().get("ready"))},
        }

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "personal_keys": True,
            "auth_mode": app_owner_mode,
            "worker_alive": store.alive(),
            "preflight": preflight(),
        }

    @app.get("/jobs")
    def jobs(request: Request):
        return {"jobs": [public(j) for j in store.list_for_owner(request.state.owner_id)]}

    @app.post("/jobs", status_code=202)
    async def create_job(
        request: Request,
        front: UploadFile = File(...),
        back: UploadFile = File(...),
        left_pillar: UploadFile = File(...),
        right_pillar: UploadFile = File(...),
        left_repeater: UploadFile = File(...),
        right_repeater: UploadFile = File(...),
        duration_seconds: float = Form(24, ge=6, le=24),
        offset_seconds: float = Form(4, ge=0, le=3600),
        quality: Literal["hybrid", "fast"] = Form("hybrid"),
        recipe: Optional[Literal["standard", "ultra"]] = Form(None),
        worldlabs_api_key: str = Form(""),
        idempotency_key: str = Header(..., min_length=8, max_length=128),
    ):
        if not re.fullmatch(r"[A-Za-z0-9._-]+", idempotency_key):
            raise HTTPException(400, "Use a UUID or plain alphanumeric Idempotency-Key.")
        if abs(duration_seconds * 4 - round(duration_seconds * 4)) > 1e-8:
            raise HTTPException(422, "Clip length must use quarter-second increments.")
        uploads = dict(zip(ROLES, [front, back, left_pillar, right_pillar, left_repeater, right_repeater]))
        if not preflight().get("ready"):
            raise HTTPException(503, "Processing dependencies are not ready; check /health.")
        personal_key = None
        if worldlabs_api_key:
            try:
                personal_key = validate_key(worldlabs_api_key)
            except CredentialError as exc:
                raise HTTPException(422, str(exc)) from None
        elif app_owner_mode != "local":
            raise HTTPException(422, "Enter your World Labs API key to create a world.")
        created = request.state.upload_started_at
        started = request.state.upload_started_monotonic
        job_id = uuid.uuid4().hex
        directory = settings.data_dir / "jobs" / job_id
        directory.mkdir(mode=0o700)
        incoming = directory / "inputs"
        incoming.mkdir(mode=0o700)
        inputs = {}
        registered = False
        try:
            for role, upload in uploads.items():
                if Path(upload.filename or "").suffix.lower() != ".mp4":
                    raise HTTPException(422, f"{role}: expected an original MP4 file.")
                size = 0
                digest = hashlib.sha256()
                destination = incoming / f"{role}.mp4"
                with destination.open("wb") as stream:
                    destination.chmod(0o600)
                    while chunk := await upload.read(1024 * 1024):
                        size += len(chunk)
                        if size > settings.max_file_bytes:
                            raise HTTPException(413, f"{role}: file exceeds the configured limit.")
                        digest.update(chunk)
                        stream.write(chunk)
                if not size:
                    raise HTTPException(422, f"{role}: empty upload.")
                inputs[role] = {
                    "path": str(destination),
                    "sha256": digest.hexdigest(),
                    "bytes": size,
                    "filename": Path(upload.filename).name,
                }
            if len({x["sha256"] for x in inputs.values()}) != 6:
                raise HTTPException(422, "Each camera must have a distinct video; duplicate content was uploaded.")
            options = {
                "duration_seconds": duration_seconds,
                "offset_seconds": offset_seconds,
                "quality": quality,
                "traffic": "fitted_meshes",
            }
            # Preserve the exact historical fingerprint when the caller omits
            # recipe. An explicit choice is a distinct immutable upload option.
            if recipe is not None:
                options["recipe"] = recipe
            fingerprint = hashlib.sha256(
                json.dumps(
                    {"inputs": {r: v["sha256"] for r, v in inputs.items()}, "options": options}, sort_keys=True
                ).encode()
            ).hexdigest()
            # Idempotency describes the caller's upload/options. An application
            # upgrade must still return that caller's original accepted job.
            options["street_recipe"] = (
                recipes.API_STREET_RECIPES[recipe] if recipe is not None else recipes.CURRENT_STREET_RECIPE
            )
            job = {
                "id": job_id,
                "status": "queued",
                "created_at": created,
                "queued_at": now(),
                "started_at": None,
                "finished_at": None,
                "current_stage": "queue",
                "options": options,
                "inputs": inputs,
                "warnings": [],
                "error": None,
                "recipe_version": recipes.CURRENT_RECIPE_VERSION,
                "stages": [
                    {
                        "name": "upload",
                        "status": "succeeded",
                        "started_at": created,
                        "finished_at": now(),
                        "elapsed_seconds": time.monotonic() - started,
                        "detail": "Six original videos stored and hashed.",
                    }
                ],
                "review": {"status": "pending", "note": "", "updated_at": None},
            }
            # Persist the source manifest before making the job visible to the worker.
            if request.state.owner_id:
                job["owner_id"] = request.state.owner_id
                idempotency_key = request.state.owner_id + ":" + idempotency_key
            if personal_key:
                credentials.save(directory, personal_key)
                job["credential_source"] = "personal"
            submission = directory / "submission.json"
            submission.write_text(json.dumps(job, indent=2) + "\n")
            submission.chmod(0o600)
            try:
                job, registered = store.create(job, idempotency_key, fingerprint)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            if app_owner_mode == "email":
                # Idempotent local retry also repairs a failed metadata registration.
                worlds.ensure(job, request.headers.get("authorization"))
            return public(job)
        finally:
            for upload in uploads.values():
                await upload.close()
            if not registered:
                shutil.rmtree(directory, ignore_errors=True)

    @app.get("/jobs/{job_id}")
    def job(job_id: str, request: Request):
        return public(get(job_id, request))

    @app.post("/jobs/{job_id}/retry", status_code=202)
    def retry(job_id: str, request: Request):
        accepted = get(job_id, request)
        if accepted["options"].get("street_recipe") not in recipes.STREET_RECIPES:
            raise HTTPException(409, "This retired recipe cannot resume. Create an Standard or Ultra job.")
        try:
            return public(store.retry(job_id))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/jobs/{job_id}/review")
    def review(job_id: str, body: Review, request: Request):
        get(job_id, request)
        try:
            return public(store.review(job_id, body.decision, body.note))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/jobs/{job_id}/publication")
    def publication(job_id: str, request: Request):
        job = get(job_id, request)
        if not job.get("owner_id"):
            raise HTTPException(409, "Sign in and upload a world to publish it.")
        return worlds.ensure(job, request.headers.get("authorization"))

    @app.post("/jobs/{job_id}/publication")
    def update_publication(job_id: str, body: Publication, request: Request):
        job = get(job_id, request)
        if not job.get("owner_id"):
            raise HTTPException(409, "Sign in and upload a world to publish it.")
        if body.published and job["status"] != "succeeded":
            raise HTTPException(409, "Wait for reconstruction to finish before publishing.")
        title, creator = body.title.strip(), body.creator_name.strip()
        if not title or not creator:
            raise HTTPException(422, "Enter a title and creator name.")
        worlds.ensure(job, request.headers.get("authorization"))
        return worlds.publish(job_id, request.headers.get("authorization"), title, creator, body.published)

    def published_job(job_id):
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise HTTPException(404, "World not found.")
        row = worlds.get(job_id, public=True)
        job = store.get(job_id)
        # RLS alone cannot attest to local worker output: verify the local owner too.
        if not row or not job or row["owner_id"] != job.get("owner_id") or job["status"] != "succeeded":
            raise HTTPException(404, "World not found.")
        return row

    def public_world(row):
        return {key: row[key] for key in ("id", "title", "creator_name", "published_at")}

    @app.get("/explore")
    def explore(offset: int = 0):
        if offset < 0 or offset > 100000:
            raise HTTPException(422, "Invalid page.")
        rows = worlds.feed(offset)
        available = []
        for row in rows:
            job = store.get(row["id"])
            if job and job.get("owner_id") == row["owner_id"] and job["status"] == "succeeded":
                available.append(public_world(row))
        return {"worlds": available, "next_offset": offset + 24 if len(rows) == 24 else None}

    @app.get("/explore/{job_id}")
    def explore_world(job_id: str):
        return public_world(published_job(job_id))

    @app.get("/explore/{job_id}/assets/{path:path}")
    def public_asset(job_id: str, path: str):
        published_job(job_id)  # Check publication on every request, including ranges.
        root = (settings.data_dir / "jobs" / job_id / "artifacts").resolve()
        target = (root / path).resolve()
        replay_root = root / "replay"
        allowed_replay = {
            ".html",
            ".js",
            ".mjs",
            ".css",
            ".json",
            ".glb",
            ".ply",
            ".spz",
            ".png",
            ".jpg",
            ".jpeg",
            ".wasm",
            ".woff2",
            ".md",
        }
        allowed = path in {"video.mp4", "poster.jpg"} or (
            path.startswith("replay/")
            and target.is_relative_to(replay_root)
            and target.suffix.lower() in allowed_replay
        )
        if not allowed or not target.is_relative_to(root) or not target.is_file():
            raise HTTPException(404, "Asset not found.")
        return FileResponse(target, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    def artifact_path(job_id, name, request, preview=False):
        job = get(job_id, request)
        if preview and not job.get("preview", {}).get("ready_at"):
            if not (name.startswith("replay/") and job.get("preview", {}).get("replay_ready_at")):
                raise HTTPException(409, "The requested preview artifact is still being built.")
        if not preview and job["status"] != "succeeded":
            if not (name.startswith("replay/") and job.get("final_replay", {}).get("ready_at")):
                raise HTTPException(409, "Artifacts are available after successful generation.")
        root = (settings.data_dir / "jobs" / job_id / "artifacts").resolve()
        if preview:
            root = (root / "preview").resolve()
        target = (root / name).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise HTTPException(404, "Artifact not found.")
        return target

    @app.api_route("/access/{token}/jobs/{job_id}/artifacts/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    @app.get("/jobs/{job_id}/artifacts/{name}")
    def artifact(job_id: str, name: str, request: Request):
        if name not in {"video.mp4", "poster.jpg", "timings.json"}:
            raise HTTPException(404, "Artifact not found.")
        return FileResponse(artifact_path(job_id, name, request))

    @app.api_route("/access/{token}/jobs/{job_id}/replay/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    @app.get("/jobs/{job_id}/replay/{path:path}")
    def replay(job_id: str, request: Request, path: str = ""):
        target = artifact_path(job_id, "replay/" + (path or "index.html"), request)
        replay_root = (settings.data_dir / "jobs" / job_id / "artifacts/replay").resolve()
        if not target.is_relative_to(replay_root):
            raise HTTPException(404, "Artifact not found.")
        if target.suffix.lower() not in {
            ".html",
            ".js",
            ".mjs",
            ".css",
            ".json",
            ".glb",
            ".ply",
            ".spz",
            ".png",
            ".jpg",
            ".jpeg",
            ".wasm",
            ".woff2",
            ".map",
            ".md",
        }:
            raise HTTPException(404, "Artifact not found.")
        return FileResponse(target)

    @app.api_route(
        "/access/{token}/jobs/{job_id}/preview/artifacts/{name}", methods=["GET", "HEAD"], include_in_schema=False
    )
    @app.get("/jobs/{job_id}/preview/artifacts/{name}")
    def preview_artifact(job_id: str, name: str, request: Request):
        if name not in {"video.mp4", "poster.jpg", "timings.json"}:
            raise HTTPException(404, "Artifact not found.")
        return FileResponse(artifact_path(job_id, name, request, preview=True))

    @app.api_route(
        "/access/{token}/jobs/{job_id}/preview/replay/{path:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    @app.get("/jobs/{job_id}/preview/replay/{path:path}")
    def preview_replay(job_id: str, request: Request, path: str = ""):
        target = artifact_path(job_id, "replay/" + (path or "index.html"), request, preview=True)
        replay_root = (settings.data_dir / "jobs" / job_id / "artifacts/preview/replay").resolve()
        if not target.is_relative_to(replay_root) or target.suffix.lower() not in {
            ".html",
            ".js",
            ".mjs",
            ".css",
            ".json",
            ".glb",
            ".ply",
            ".spz",
            ".png",
            ".jpg",
            ".jpeg",
            ".wasm",
            ".woff2",
            ".map",
            ".md",
        }:
            raise HTTPException(404, "Artifact not found.")
        return FileResponse(target)

    if remote:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[site_origin],
            allow_methods=["POST"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
            max_age=600,
        )
    return app


app = create_app()
