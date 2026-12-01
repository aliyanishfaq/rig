"""Progressive full-route plus compact-local reconstruction orchestration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue
import shutil
from threading import Event, RLock

from .client import AtlasClient, AtlasError, digest, read, save, utc_now
from .local import generate_local, build_local_splats
from .blend import blend_worlds, handover_policy
from ..recipes import EXPOSURE_STREET_RECIPE, COMPOSITE_STREET_RECIPE, STREET_RECIPES

ROUTE_STRATEGY = "omit_unused_full_local_route_v1"


def _execution_identity(job_dir, private, legacy_identity, street_recipe, preserve_route=False):
    """New Standard jobs opt in; existing accepted execution identities stay pinned."""
    path = private / "combined-input-identity.json"
    optimized = {**legacy_identity, "version": 3, "route_strategy": ROUTE_STRATEGY}
    if path.exists():
        saved = read(path)
        if saved == legacy_identity:
            return saved, False
        if not preserve_route and street_recipe == EXPOSURE_STREET_RECIPE and saved == optimized:
            return saved, True
        raise AtlasError("Combined-world inputs or quality changed. Create a new job.")
    # A partial old run must not acquire a new scheduling contract merely because
    # its combined identity is missing. Preserve its accepted request namespaces.
    previous_artifacts = any((job_dir / "route/provider-private").rglob("*"))
    previous_artifacts |= any(path.name.startswith("atlas_") for path in private.iterdir())
    enabled = street_recipe == EXPOSURE_STREET_RECIPE and not preserve_route and not previous_artifacts
    return (optimized if enabled else legacy_identity), enabled


def _route_decision(private, local_policy):
    from .blend import handover_policy

    policy = handover_policy(local_policy)
    decision = {
        "version": 1,
        "strategy": ROUTE_STRATEGY,
        "status": "skipped_unused_route" if policy["full_local_field"] else "route_required",
        "combined_input_identity_sha256": digest(private / "combined-input-identity.json"),
        "local_camera_policy": local_policy,
        "handover_policy": policy,
        "omitted_stages": ["atlas_generation", "atlas_splats"] if policy["full_local_field"] else [],
        "omitted_inspection_variants": ["route-draft"] if policy["full_local_field"] else [],
        "cleanup_policy": "Unchanged complete prepared bank; no source images removed.",
        "reason": (
            "Existing full_local_field assigns zero weight to every route Gaussian; "
            "publish the unchanged source-exposure-corrected local field."
            if policy["full_local_field"]
            else "The existing spatial policy can retain route Gaussians."
        ),
    }
    path = private / "route-execution.json"
    if path.exists() and read(path) != decision:
        raise AtlasError("The pinned route execution decision changed. Create a new job.")
    if not path.exists():
        save(path, decision)
    return policy, path


def _local_only_world(local, policy, skipped_receipt, output, *, name):
    """Materialize exactly the selected local bytes with an honest skip receipt."""
    from .blend import read_ply

    if not policy.get("full_local_field") or read(skipped_receipt)["status"] != "skipped_unused_route":
        raise AtlasError("A local-only street requires the existing full-local spatial policy.")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    identity = {
        "version": 1,
        "local_sha256": digest(local["ply_path"]),
        "policy": policy,
        "route_execution_sha256": digest(skipped_receipt),
    }
    identity_path = output / "input-identity.json"
    if identity_path.exists() and read(identity_path) != identity:
        raise AtlasError("A local-only composition input changed. Create a new job.")
    save(identity_path, identity)
    receipt_path = output / "receipt.json"
    path = output / "street.ply"
    if receipt_path.exists():
        if (
            not path.is_file()
            or digest(path) != read(receipt_path)["output_sha256"]
            or digest(path) != identity["local_sha256"]
        ):
            raise AtlasError("The completed local-only street changed.")
    else:
        rows, _ = read_ply(local["ply_path"])
        count = len(rows)
        del rows
        temporary = output / "street.ply.partial"
        shutil.copyfile(local["ply_path"], temporary)
        if digest(temporary) != identity["local_sha256"]:
            raise AtlasError("The local field changed during composition.")
        temporary.replace(path)
        save(
            receipt_path,
            {
                "created_utc": utc_now(),
                "output_vertices": count,
                "output_sha256": identity["local_sha256"],
                "input_identity_sha256": digest(identity_path),
                "route_execution_sha256": identity["route_execution_sha256"],
                "route_state": "skipped_unused_route",
                "sources": [
                    {
                        "role": "local",
                        "input_vertices": count,
                        "retained_vertices": count,
                        "attenuated_vertices": 0,
                        "discarded_zero_weight": 0,
                    }
                ],
                "coordinate_frame": "Original prepared metric Rig world; no transform applied.",
                "spatial_policy": policy["support_basis"],
                "preserved": "Exact local PLY bytes; route generation and lifting omitted because every route weight is zero.",
            },
        )
    return {"id": output.name, "name": name, "ply_path": path, "receipt": receipt_path}


def _serialize(result):
    return {
        key: (
            [{k: str(v) if isinstance(v, Path) else v for k, v in row.items()} for row in value]
            if key == "variants"
            else str(value)
            if isinstance(value, Path)
            else value
        )
        for key, value in result.items()
    }


def _restore(result):
    result = dict(result)
    for key in ("ply_path", "spz_path", "receipt"):
        if result.get(key):
            result[key] = Path(result[key])
    result["variants"] = [
        {
            key: Path(value) if key in ("ply_path", "receipt", "spz_path") and value else value
            for key, value in row.items()
        }
        for row in result.get("variants", [])
    ]
    return result


def _valid_result(result):
    if not Path(result["ply_path"]).is_file() or not Path(result["receipt"]).is_file():
        return False
    receipt = read(result["receipt"])
    execution = receipt.get("route_execution")
    if execution and (not Path(execution["receipt"]).is_file() or digest(execution["receipt"]) != execution["sha256"]):
        return False
    if digest(result["ply_path"]) != receipt["world_sha256"]:
        return False
    for variant in result["variants"]:
        if (
            not Path(variant["ply_path"]).is_file()
            or digest(variant["ply_path"]) != receipt["variant_sha256"][variant["id"]]
        ):
            return False
    return True


def _compose_result(
    job_dir, quality, route, local_draft, blend_draft, *, local_refined=None, final_blend=None, route_execution=None
):
    selected = final_blend or blend_draft
    if route is None and (route_execution is None or read(route_execution)["status"] != "skipped_unused_route"):
        raise AtlasError("An absent route requires a verified unused-route execution receipt.")
    variants = (
        [{"id": "route-draft", "name": "Full route draft", "ply_path": route["ply_path"], "receipt": route["receipt"]}]
        if route is not None
        else []
    )
    variants += [
        dict(local_draft, name="Local draft · middle of route"),
        dict(blend_draft, id="combined-draft", name="Combined draft"),
    ]
    if local_refined:
        variants += [
            dict(local_refined, name="Local refined · middle of route"),
            dict(final_blend, id="combined-refined", name="Combined refined"),
        ]
    warnings = list(route.get("warnings", []) if route is not None else []) + [
        "The combined street uses one fixed spatial blend, recorded in its recipe receipt.",
        "Inspect route seams and free-camera views. Local completion can disagree with the full-route field.",
    ]
    private = job_dir / "provider-private"
    stages = []
    for directory in [job_dir / "route/provider-private", private]:
        for stage in [
            "atlas_cleanup",
            "atlas_generation",
            "atlas_splats",
            "atlas_local_generation",
            "atlas_local_draft",
            "atlas_local_refined",
        ]:
            path = directory / stage / "timing.json"
            if path.exists():
                row = {**read(path), "branch": str(directory.relative_to(job_dir))}
                stages.append(row)
    receipt_path = selected["ply_path"].parent / "recipe-receipt.json"
    execution = (
        {"status": read(route_execution)["status"], "receipt": str(route_execution), "sha256": digest(route_execution)}
        if route_execution
        else None
    )
    save(
        receipt_path,
        {
            "created_utc": utc_now(),
            "quality": quality,
            "world_sha256": digest(selected["ply_path"]),
            "blend_receipt_sha256": digest(selected["receipt"]),
            "variant_sha256": {variant["id"]: digest(variant["ply_path"]) for variant in variants},
            "operation_timings": stages,
            "local_policy_sha256": digest(private / "local-camera-policy.json"),
            "blend_policy_sha256": digest(private / "blend-policy.json"),
            "warnings": warnings,
            **({"route_execution": execution} if execution else {}),
            "note": (
                "The route is unused by the exact full-local policy and was not generated. Local field bytes are unchanged."
                if route is None
                else "Route and local generation overlap after shared cleanup. Local draft/refinement reuse the identical local generated RGBD bank. One persistent metric blend is rendered at every time."
            ),
        },
    )
    return {
        "ply_path": selected["ply_path"],
        "spz_path": None,
        "receipt": receipt_path,
        "warnings": warnings,
        "variants": variants,
        "coordinate_frame": "Rig X-forward Y-left Z-up, metres",
        "quality": quality,
        "is_preview": local_refined is None and quality == "hybrid",
        **({"route_state": "skipped_unused_route" if route is None else "draft"} if execution else {}),
    }


def build_combined(
    job_dir,
    prepared_manifest,
    *,
    quality,
    progress,
    on_preview=None,
    street_recipe=None,
    _after_cleanup=None,
    _cancel_event=None,
    _preserve_route=False,
):
    from .atlas import build_world, prepare_cleanup, _input_identity, WORLD_PROMPT

    street_recipe = street_recipe or EXPOSURE_STREET_RECIPE
    if street_recipe not in STREET_RECIPES:
        raise AtlasError("Unknown street recipe. Create a job with a supported recipe.")
    if street_recipe == COMPOSITE_STREET_RECIPE:
        from .composite import build_composite

        return build_composite(job_dir, prepared_manifest, quality=quality, progress=progress, on_preview=on_preview)
    job_dir, prepared_manifest = Path(job_dir), Path(prepared_manifest)
    private = job_dir / "provider-private"
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    prepared_input, source_identity = _input_identity(prepared_manifest, "draft")
    identity = {"version": 2, "quality": quality, "prepared": source_identity, "street_recipe": street_recipe}
    identity_path = private / "combined-input-identity.json"
    identity, optimize_route = _execution_identity(job_dir, private, identity, street_recipe, _preserve_route)
    if not identity_path.exists():
        save(identity_path, identity)
    result_path = private / "combined-result.json"
    if result_path.exists():
        result = _restore(read(result_path))
        if not _valid_result(result):
            raise AtlasError("A completed combined-world artifact changed or is missing.")
        if _after_cleanup is not None:
            cleaned = read(job_dir / "route/provider-private/atlas_cleanup/outputs/operation.json")["response"][
                "frames"
            ]
            _after_cleanup(prepared_input, cleaned, read(prepared_input["ego_actor_path"]))
        progress("atlas_combined", "succeeded", "Reused this job’s verified combined street; no new service request.")
        return result
    cancel = _cancel_event if _cancel_event is not None else Event()
    lock = RLock()

    def emit(name, status="running", detail=""):
        with lock:
            progress(name, status, detail)

    def exposure(result, manifest, policy, label):
        from .appearance import match_source_exposure

        stage = "atlas_" + label + "_exposure"
        emit(stage, "running", "Matching one shared street exposure to this anchor’s original camera photographs.")
        balanced = match_source_exposure(result, manifest, policy, job_dir / "appearance" / label)
        emit(stage, "succeeded", "Source exposure checked; geometry and opacity are unchanged.")
        return balanced

    cleaned_queue = Queue(maxsize=1)

    def after_cleanup(manifest, cleaned, actor):
        cleaned_queue.put((manifest, cleaned, actor))

    executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix="rig-atlas")
    try:
        route_execution = expected_policy = None
        if optimize_route:
            if cancel.is_set():
                raise AtlasError("World generation was cancelled.")
            cleanup = prepare_cleanup(job_dir / "route", prepared_manifest, progress=emit, cancel_event=cancel)
            manifest, cleaned, actor = (cleanup[k] for k in ("manifest", "cleaned", "actor"))
            from .local import local_camera_bank

            _, _, expected_policy = local_camera_bank(manifest, cleaned, actor)
            _, route_execution = _route_decision(private, expected_policy)
            skip_route = read(route_execution)["status"] == "skipped_unused_route"
            route_future = (
                None
                if skip_route
                else executor.submit(
                    build_world,
                    job_dir / "route",
                    prepared_manifest,
                    quality="draft",
                    progress=emit,
                    _cancel_event=cancel,
                    _prepared_cleanup=cleanup,
                )
            )
            emit("atlas_route_plan", "succeeded", read(route_execution)["reason"])
        else:
            route_future = executor.submit(
                build_world,
                job_dir / "route",
                prepared_manifest,
                quality="draft",
                progress=emit,
                _after_cleanup=after_cleanup,
                _cancel_event=cancel,
            )
            while True:
                try:
                    manifest, cleaned, actor = cleaned_queue.get(timeout=1)
                    break
                except Empty:
                    if route_future.done():
                        route_future.result()
                        raise AtlasError("The route stage completed without a reusable cleaned camera bank.")
        client = AtlasClient(private, emit)
        client.cancel_event = cancel
        if _after_cleanup is not None:
            _after_cleanup(manifest, cleaned, actor)
        local_generation = executor.submit(generate_local, client, manifest, cleaned, actor, WORLD_PROMPT)
        frames, generated_dir, local_policy = local_generation.result()
        if expected_policy is not None and local_policy != expected_policy:
            raise AtlasError("The local camera policy changed after the route execution decision.")
        # Launch the long quality stage before waiting for either draft branch.
        refined_future = (
            executor.submit(build_local_splats, client, frames, generated_dir, local_policy, WORLD_PROMPT, refined=True)
            if quality == "hybrid"
            else None
        )
        draft_future = executor.submit(
            build_local_splats, client, frames, generated_dir, local_policy, WORLD_PROMPT, refined=False
        )
        route = route_future.result() if route_future is not None else None
        local_draft = exposure(draft_future.result(), manifest, local_policy, "middle_draft")
        policy = handover_policy(local_policy)
        policy_path = private / "blend-policy.json"
        if policy_path.exists() and read(policy_path) != policy:
            raise AtlasError("The saved spatial blend policy changed.")
        save(policy_path, policy)
        emit(
            "atlas_blend_draft",
            "running",
            "Combining both draft fields with fixed spatial opacity weights."
            if route is not None
            else "Publishing the unchanged local draft; the spatial policy uses no route field.",
        )
        blend_draft = (
            blend_worlds(
                route["ply_path"],
                local_draft["ply_path"],
                actor,
                policy,
                job_dir / "combined-draft",
                name="Combined draft",
            )
            if route is not None
            else _local_only_world(
                local_draft, policy, route_execution, job_dir / "combined-draft", name="Combined draft"
            )
        )
        preview = _compose_result(job_dir, quality, route, local_draft, blend_draft, route_execution=route_execution)
        save(private / "preview-result.json", _serialize(preview))
        emit(
            "atlas_blend_draft",
            "succeeded",
            "The combined draft is ready; geometry remains fixed during playback and orbit.",
        )
        if quality == "fast":
            save(result_path, _serialize(preview))
            return preview
        if on_preview is not None:
            # Deliberately on the caller thread. Refinement continues in its polling thread.
            on_preview(preview)
        emit(
            "atlas_refinement_wait", "running", "Combined draft is available while the same local RGBD bank is refined."
        )
        local_refined = exposure(refined_future.result(), manifest, local_policy, "middle_refined")
        emit("atlas_refinement_wait", "succeeded", "The local refinement is ready for spatial composition.")
        emit(
            "atlas_blend_refined",
            "running",
            "Replacing the local draft component with its refined persistent field."
            if route is not None
            else "Publishing the unchanged refined local street.",
        )
        final_blend = (
            blend_worlds(
                route["ply_path"], local_refined["ply_path"], actor, policy, job_dir / "world", name="Combined refined"
            )
            if route is not None
            else _local_only_world(local_refined, policy, route_execution, job_dir / "world", name="Combined refined")
        )
        result = _compose_result(
            job_dir,
            quality,
            route,
            local_draft,
            blend_draft,
            local_refined=local_refined,
            final_blend=final_blend,
            route_execution=route_execution,
        )
        save(result_path, _serialize(result))
        emit(
            "atlas_blend_refined",
            "succeeded",
            "The refined local component is merged into the fixed route world."
            if route is not None
            else "The refined local street is ready; no unused route was generated.",
        )
        return result
    except BaseException:
        cancel.set()
        raise
    finally:
        if _cancel_event is None:
            cancel.set()
        executor.shutdown(wait=True, cancel_futures=True)
