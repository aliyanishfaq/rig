"""Build this upload's complete R9 world, then add its distance Chisel anchor.

The route is generated once. A second neighborhood uses only the new middle
exposures; shared cleaned photographs retain their original provider assets.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Event, RLock

from .client import AtlasClient, AtlasError, digest, read, save, utc_now
from .geometry import manifest_context_indices
from .local import generate_local, build_local_splats
from .blend import blend_worlds, handover_policy
from ..recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE


def source_key(view):
    """Identity includes actual exposure and pose, independent of group labels."""
    keys = (
        "camera",
        "source_frame_index",
        "source_pts_seconds",
        "time_seconds",
        "source_video_sha256",
        "image_sha256",
        "keep_mask_sha256",
        "width",
        "height",
        "K",
        "c2w",
    )
    try:
        return json.dumps({k: view[k] for k in keys}, sort_keys=True, allow_nan=False)
    except (KeyError, ValueError, TypeError) as error:
        raise AtlasError("Composite source views require complete exposure and pose witnesses.") from error


def validate_banks(primary, distance):
    if "anchor_selection" in primary or "anchor_selection" not in distance:
        raise AtlasError("Composite preparation requires a temporal primary and witnessed distance bank.")
    for key in ("ego_actor_path", "render_calibration_path"):
        if digest(primary[key]) != digest(distance[key]):
            raise AtlasError("Composite banks must share the exact actor and calibration.")
    for key in ("world_origin", "duration_seconds", "input_sha256"):
        if primary.get(key) != distance.get(key):
            raise AtlasError("Composite banks must share the same input, origin and duration.")
    first = manifest_context_indices(primary)
    second = manifest_context_indices(distance)
    for a, b in zip(first[:2] + first[8:], second[:2] + second[8:]):
        if source_key(primary["views"][a]) != source_key(distance["views"][b]):
            raise AtlasError("Composite endpoint exposures must stay unchanged.")
    identical = all(
        source_key(primary["views"][a]) == source_key(distance["views"][b]) for a, b in zip(first[2:8], second[2:8])
    )
    declared = primary.get("distance_anchor_plan", {}).get("reuse_primary_neighborhood")
    if declared is not None and declared != identical:
        raise AtlasError("The saved distance-anchor reuse plan disagrees with its source exposures.")
    return identical


def later_handover_policy(local_policy):
    policy = handover_policy(local_policy)
    anchor = policy["anchor_arclength_m"]
    policy.update(
        handover_interval_arclength_m=[anchor - 6.0, anchor],
        full_local_field=False,
        support_basis="Fixed later spatial handover from distance anchor minus6m to anchor; "
        "linear opacity, endpoint extrapolation, no camera/time switching.",
    )
    return policy


def clean_distance_bank(client, primary, cleaned, distance):
    """Reuse same-job source exposures; clean only previously unseen middles."""
    from .atlas import _prepare_images, _cleanup_policy, _cleanup_preservation
    from .axes import check_frames

    if len(cleaned) != len(primary["views"]):
        raise AtlasError("The primary cleaned bank does not match its prepared views.")
    available = {source_key(view): frame for view, frame in zip(primary["views"], cleaned)}
    missing = [i for i, view in enumerate(distance["views"]) if source_key(view) not in available]
    middle = set(manifest_context_indices(distance)[2:8])
    if set(missing) - middle:
        raise AtlasError("Only distinct middle exposures may require distance cleanup.")
    plan = {
        "version": 1,
        "missing_indices": missing,
        "reused_indices": [i for i in range(len(distance["views"])) if i not in missing],
        "source_keys": [source_key(view) for view in distance["views"]],
    }
    path = client.directory / "cleanup-reuse-plan.json"
    if path.exists() and read(path) != plan:
        raise AtlasError("Distance cleanup inputs changed after this job started.")
    save(path, plan)
    replacements = {}
    if missing:
        subset = {**distance, "views": [distance["views"][i] for i in missing]}
        conditioned = _prepare_images(subset, client.directory / "conditioning")
        assets = client.upload_many([p for frame in conditioned for p in (frame["image_path"], frame["mask_path"])])
        targets = [
            {"camera": frame["camera"], "imageAsset": assets[2 * i], "maskAsset": assets[2 * i + 1]}
            for i, frame in enumerate(conditioned)
        ]
        policy = _cleanup_policy(client.directory)
        request = {
            "targetFrames": targets,
            "prompt": policy["requested_prompt"],
            "enhancePrompt": policy["enhance_prompt"],
            "returnDepth": True,
            "modelParameters": {"seed": 42},
        }
        operation, directory = client.run("atlasChisel", request, "atlas_cleanup")
        frames = operation["response"]["frames"]
        checks = check_frames(frames, [frame["camera"] for frame in conditioned], directory)
        save(client.directory / "cleanup-camera-depth-check.json", checks)
        save(client.directory / "cleanup-mask-preservation.json", _cleanup_preservation(frames, conditioned, directory))
        save(
            client.directory / "cleanup-prompt.json",
            {
                "policy": policy,
                "requested_prompt": request["prompt"],
                "prompt_used": operation["response"].get("promptUsed"),
            },
        )
        replacements = dict(zip(missing, frames))
    return [
        copy.deepcopy(replacements[i] if i in replacements else available[source_key(view)])
        for i, view in enumerate(distance["views"])
    ]


def _compose(job_dir, quality, base, distance, selected, *, preview, reuse, draft=None):
    variants = [dict(row, id="r9-" + row["id"], name="R9 · " + row["name"]) for row in base["variants"]]
    if distance is not None:
        variants.append(
            dict(
                distance,
                id="distance-" + ("draft" if preview or quality == "fast" else "refined"),
                name="Distance Chisel " + ("draft" if preview or quality == "fast" else "refined"),
            )
        )
    if draft is not None and selected["ply_path"] != draft["ply_path"]:
        variants.append(dict(draft, id="composite-draft", name="R9 + distance Chisel draft"))
    label = "draft" if preview or quality == "fast" else "refined"
    variants.append(
        {
            "id": "composite-" + label,
            "name": "R9 + distance Chisel " + label,
            "ply_path": selected["ply_path"],
            "receipt": selected["receipt"],
        }
    )
    warnings = list(base.get("warnings", [])) + [
        "The distance neighborhood uses a fixed later spatial blend. Inspect seams and vehicle occlusion.",
        "Identical source neighborhoods reuse R9 directly; no independent distance field is generated."
        if reuse
        else "Both neighborhoods come from this upload and keep its actual exposure poses and shared origin.",
    ]
    private = job_dir / "provider-private"
    timings = []
    for path in sorted(job_dir.rglob("timing.json")):
        timings.append({**read(path), "branch": str(path.parent.relative_to(job_dir))})
    receipt = private / ("composite-preview-receipt.json" if preview else "composite-receipt.json")
    identity = read(private / "composite-input-identity.json")
    policy_path = private / "distance-blend-policy.json"
    route_state = base.get("route_state", "draft")
    route_execution = read(base["receipt"]).get("route_execution")
    save(
        receipt,
        {
            "created_utc": utc_now(),
            "street_recipe": COMPOSITE_STREET_RECIPE,
            "quality": quality,
            "field_quality": label,
            "reused_primary_neighborhood": reuse,
            "source_manifests": identity["source_manifests"],
            "input_identity_sha256": digest(private / "composite-input-identity.json"),
            "base_world_sha256": digest(base["ply_path"]),
            "base_receipt_sha256": digest(base["receipt"]),
            "distance_world_sha256": digest(distance["ply_path"]) if distance is not None else None,
            "refinement_states": {
                "route": route_state,
                "r9_temporal_local": label,
                "distance_local": "reused_r9" if reuse else label,
            },
            "later_handover_interval_arclength_m": read(policy_path)["handover_interval_arclength_m"]
            if policy_path.exists()
            else None,
            "world_sha256": digest(selected["ply_path"]),
            "variant_sha256": {v["id"]: digest(v["ply_path"]) for v in variants},
            **({"route_execution": route_execution} if route_execution else {}),
            "operation_timings": timings,
            "warnings": warnings,
            "composition": "Complete exposure-corrected R9 + exposure-corrected distance Chisel, anchor minus6m to anchor.",
        },
    )
    return {
        "ply_path": selected["ply_path"],
        "spz_path": None,
        "receipt": receipt,
        "warnings": warnings,
        "variants": variants,
        "quality": quality,
        "field_quality": label,
        "coordinate_frame": "Rig X-forward Y-left Z-up, metres",
        "is_preview": preview,
        **({"route_state": route_state} if route_execution else {}),
    }


def require_refined_base(base):
    refined = next((v for v in base["variants"] if v["id"] == "combined-refined"), None)
    local = next((v for v in base["variants"] if v["id"] == "local-refined"), None)
    if (
        base.get("quality") != "hybrid"
        or base.get("is_preview")
        or not refined
        or not local
        or Path(refined["ply_path"]) != Path(base["ply_path"])
    ):
        raise AtlasError("Final composite requires the complete refined R9 base.")


def build_composite(job_dir, prepared_manifest, *, quality, progress, on_preview=None):
    from .atlas import _input_identity, WORLD_PROMPT
    from .hybrid import build_combined, _restore, _serialize, _valid_result
    from .appearance import match_source_exposure

    if quality not in ("fast", "hybrid"):
        raise AtlasError("Composite streets require fast or hybrid quality.")
    job_dir, prepared_manifest = Path(job_dir).resolve(), Path(prepared_manifest).resolve()
    primary, source_identity = _input_identity(prepared_manifest, "draft")
    distance_path = Path(primary.get("distance_anchor_manifest_path", ""))
    if (
        not distance_path.is_absolute()
        or not distance_path.is_file()
        or not distance_path.resolve().is_relative_to(job_dir)
    ):
        raise AtlasError("The distance anchor must be prepared inside this upload job.")
    distance, distance_identity = _input_identity(distance_path, "draft")
    for bank, checked in ((primary, source_identity), (distance, distance_identity)):
        if any(
            v.get("image_sha256") != row["image_sha256"] or v.get("keep_mask_sha256") != row["keep_mask_sha256"]
            for v, row in zip(bank["views"], checked["views"])
        ):
            raise AtlasError("A composite source photograph or mask changed.")
    reuse = validate_banks(primary, distance)
    private = job_dir / "provider-private"
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    identity = {
        "version": 1,
        "recipe": COMPOSITE_STREET_RECIPE,
        "quality": quality,
        "primary": source_identity,
        "distance": distance_identity,
        "reuse_primary_neighborhood": reuse,
        "source_manifests": {
            "primary": {"path": str(prepared_manifest), "sha256": source_identity["manifest_sha256"]},
            "distance": {"path": str(distance_path), "sha256": distance_identity["manifest_sha256"]},
        },
    }
    identity_path = private / "composite-input-identity.json"
    optimized_identity = {**identity, "version": 2, "base_route_strategy": "omit_unused_full_local_route_v1"}
    preserve_route = False
    if identity_path.exists():
        previous = read(identity_path)
        if previous == identity:
            preserve_route = True
        elif previous == optimized_identity:
            identity = optimized_identity
        else:
            raise AtlasError("Composite inputs or quality changed. Create a new job.")
    else:
        identity = optimized_identity
    save(identity_path, identity)
    result_path = private / "composite-result.json"
    if result_path.exists():
        result = _restore(read(result_path))
        if not _valid_result(result):
            raise AtlasError("A completed composite artifact changed or is missing.")
        progress("atlas_composite", "succeeded", "Reused this upload’s verified composite street.")
        return result
    cancel, lock, clean_queue, preview_queue = Event(), RLock(), Queue(), Queue()

    def emit(name, status="running", detail=""):
        with lock:
            progress(name, status, detail)

    def wait_item(queue, future):
        while True:
            try:
                return queue.get(timeout=0.2)
            except Empty:
                if future.done():
                    value = future.result()
                    return value

    def base_preview(future):
        value = wait_item(preview_queue, future)
        if not value.get("is_preview"):
            # A completed R9 base can resume while only the distance branch is
            # unfinished. Its saved draft remains the matching preview source.
            path = job_dir / "r9-base/provider-private/preview-result.json"
            if not path.exists():
                raise AtlasError("The completed R9 base is missing its draft checkpoint.")
            value = _restore(read(path))
            if not _valid_result(value):
                raise AtlasError("The saved R9 draft changed or is missing.")
        return value

    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="rig-composite")
    try:
        base_future = pool.submit(
            build_combined,
            job_dir / "r9-base",
            prepared_manifest,
            quality=quality,
            progress=lambda name, status="running", detail="": emit("r9_" + name, status, detail),
            on_preview=lambda result: preview_queue.put(result),
            street_recipe=EXPOSURE_STREET_RECIPE,
            _after_cleanup=lambda manifest, cleaned, actor: clean_queue.put((manifest, cleaned, actor)),
            _cancel_event=cancel,
            _preserve_route=preserve_route,
        )
        if reuse:
            emit(
                "atlas_distance_reuse",
                "succeeded",
                "The actual six middle exposures match R9; reusing its neighborhood.",
            )
            if quality == "hybrid":
                base_draft = base_preview(base_future)
                preview = _compose(job_dir, quality, base_draft, None, base_draft, preview=True, reuse=True)
                if on_preview is not None:
                    on_preview(preview)
            base = base_future.result()
            if quality == "hybrid":
                require_refined_base(base)
            result = _compose(job_dir, quality, base, None, base, preview=False, reuse=True)
        else:
            cleaned_payload = wait_item(clean_queue, base_future)
            if not isinstance(cleaned_payload, tuple):
                raise AtlasError("R9 completed without its reusable cleaned photographs.")
            _, cleaned, actor = cleaned_payload
            client = AtlasClient(
                job_dir / "distance/provider-private",
                lambda name, status="running", detail="": emit("distance_" + name, status, detail),
            )
            client.cancel_event = cancel
            distance_cleaned = clean_distance_bank(client, primary, cleaned, distance)
            frames, directory, local_policy = generate_local(client, distance, distance_cleaned, actor, WORLD_PROMPT)
            policy = later_handover_policy(local_policy)
            policy_path = private / "distance-blend-policy.json"
            if policy_path.exists() and read(policy_path) != policy:
                raise AtlasError("The saved distance handover policy changed.")
            save(policy_path, policy)

            def finish(refined):
                field = build_local_splats(client, frames, directory, local_policy, WORLD_PROMPT, refined=refined)
                label = "distance_refined" if refined else "distance_draft"
                emit(
                    "atlas_" + label + "_exposure", "running", "Matching the distance street to its source photographs."
                )
                field = match_source_exposure(field, distance, local_policy, job_dir / "appearance" / label)
                emit("atlas_" + label + "_exposure", "succeeded", "Distance source exposure checked.")
                return field

            refined_future = pool.submit(finish, True) if quality == "hybrid" else None
            draft_future = pool.submit(finish, False)
            local_draft = draft_future.result()
            base_draft = base_preview(base_future) if quality == "hybrid" else base_future.result()
            draft = blend_worlds(
                base_draft["ply_path"],
                local_draft["ply_path"],
                actor,
                policy,
                job_dir / "combined-draft",
                name="R9 + distance Chisel draft",
            )
            preview = _compose(
                job_dir, quality, base_draft, local_draft, draft, preview=quality == "hybrid", reuse=False
            )
            save(private / "preview-result.json", _serialize(preview))
            if quality == "fast":
                result = preview
            else:
                if on_preview is not None:
                    on_preview(preview)
                base, local = base_future.result(), refined_future.result()
                require_refined_base(base)
                final = blend_worlds(
                    base["ply_path"],
                    local["ply_path"],
                    actor,
                    policy,
                    job_dir / "world",
                    name="R9 + distance Chisel refined",
                )
                result = _compose(job_dir, quality, base, local, final, preview=False, reuse=False, draft=draft)
        save(result_path, _serialize(result))
        emit("atlas_composite", "succeeded", "The composite street is ready as one persistent field.")
        return result
    finally:
        cancel.set()
        pool.shutdown(wait=True, cancel_futures=True)
