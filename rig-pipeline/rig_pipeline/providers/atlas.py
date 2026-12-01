"""Fresh six-camera RGBD completion and persistent World Labs street generation.

Private operation responses can contain signed URLs. Only world/street.ply,
world/source.spz, and world/receipt.json are intended for publication.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import shutil
import tempfile
import traceback

import numpy as np
from PIL import Image
from .client import AtlasClient, AtlasError, cli_environment, digest, local_asset, read, save, schema_document, utc_now
from .geometry import camera, manifest_context_indices, crop, target_cameras
from .axes import check_frames, choose_basis, depth_image
from .spz import read_spz, transform, write_ply

CLEANUP_PROMPT = (
    "Remove every car, SUV, van, truck, bus, motorcycle, bicycle, cyclist and person from all views of "
    "this same street, including their wheels, shadows and reflected headlight or tail-light patches. "
    "Fill the masked areas with the empty continuous road, lane markings, sidewalks and building "
    "surfaces behind them. Keep travel lanes and curbs empty: no vehicles, people or invented headlights. "
    "Preserve the recognizable architecture, road layout, trees, signs, traffic signals, weather, "
    "time of day and lighting shown by the input photographs. Maintain one coherent empty street "
    "across all camera positions."
)
WORLD_PROMPT = (
    "The same recognizable street shown in the reference photographs, with empty road and sidewalks. "
    "Complete a beautiful coherent continuous street along the supplied camera route. Preserve the "
    "observed architecture, road layout, lane markings, vegetation, signs, weather, time of day and "
    "lighting. Solid road and building surfaces, natural distant surroundings, consistent scale and "
    "perspective. No vehicles, bicycles, people or isolated vehicle headlights."
)


def preflight():
    checks = []
    try:
        cli_environment(require_key=False)
        checks.append(
            {
                "name": "World Labs CLI",
                "ok": True,
                "detail": "Installed CLI; credentials are supplied per job. No billable request made.",
            }
        )
    except AtlasError as exc:
        checks.append({"name": "World Labs CLI", "ok": False, "detail": str(exc)})
    try:
        with tempfile.TemporaryDirectory(prefix="rig-atlas-preflight-") as folder:
            schema_document(Path(folder))
        checks.append(
            {
                "name": "Atlas API schema",
                "ok": True,
                "detail": "Official cleanup, RGBD generation and splat request schemas available.",
            }
        )
    except AtlasError as exc:
        checks.append({"name": "Atlas API schema", "ok": False, "detail": str(exc)})
    try:
        from .axes import cv2

        with tempfile.TemporaryDirectory(prefix="rig-exr-preflight-") as folder:
            path = Path(folder) / "depth.exr"
            if not cv2.imwrite(str(path), np.ones((2, 3), dtype="f4")):
                raise ValueError("EXR writer unavailable")
            if depth_image(path).shape != (2, 3):
                raise ValueError("EXR reader unavailable")
        checks.append(
            {
                "name": "Atlas depth and SPZ decoder",
                "ok": True,
                "detail": "EXR depth codec, NumPy and SciPy available locally.",
            }
        )
    except Exception:
        checks.append(
            {
                "name": "Atlas depth and SPZ decoder",
                "ok": False,
                "detail": "Install OpenCV with OpenEXR support, NumPy and SciPy on the worker.",
            }
        )
    return checks


def _reference(asset):
    if not asset.get("assetId"):
        raise AtlasError("Atlas output is missing a reusable asset identifier.")
    return {"assetId": asset["assetId"]}


def _cleanup_policy(private):
    """Freeze prompt policy per job, including jobs accepted by the older recipe."""
    path = private / "cleanup-policy.json"
    if path.exists():
        return read(path)
    previous = private / "atlas_cleanup/request.json"
    if previous.exists():
        request = read(previous)
        policy = {
            "version": 1 if not request.get("enhancePrompt") else 2,
            "enhance_prompt": bool(request.get("enhancePrompt", False)),
            "requested_prompt": request["prompt"],
            "basis": "Preserved previously saved cleanup request.",
        }
    else:
        policy = {
            "version": 2,
            "enhance_prompt": True,
            "requested_prompt": CLEANUP_PROMPT,
            "basis": "Enhanced cleanup prompt; actual service prompt retained for provenance.",
        }
    save(path, policy)
    return policy


def _posed(frame):
    depth = {
        key: (_reference(value) if value is not None else None) if key.endswith("Asset") else value
        for key, value in frame["depth"].items()
    }
    return {"camera": frame["camera"], "imageAsset": _reference(frame["imageAsset"]), "depth": depth}


def _generation_inputs(private, actor):
    """An already submitted target bank never changes after a provider upgrade."""
    request_path = private / "atlas_generation/request.json"
    policy_path = private / "target-camera-policy.json"
    if request_path.exists():
        return read(request_path)["targetCameras"]
    version = read(policy_path).get("version", 1) if policy_path.exists() else 2
    targets, receipt = target_cameras(actor, policy_version=version)
    if not policy_path.exists():
        save(policy_path, receipt)
    return targets


def _input_identity(prepared_manifest, quality):
    manifest = read(prepared_manifest)
    views = manifest.get("views", [])
    manifest_context_indices(manifest)
    identity = {
        "manifest_sha256": digest(prepared_manifest),
        "quality": quality,
        "version": 1,
        "views": [],
        "trajectory_sha256": digest(manifest["ego_actor_path"]),
        "render_calibration_sha256": digest(manifest["render_calibration_path"]),
    }
    identifiers = set()
    for view in views:
        if view.get("split") != "train":
            raise AtlasError("Reserved photographs cannot be supplied to the world generator.")
        if view["id"] in identifiers:
            raise AtlasError("Prepared image identifiers must be unique.")
        identifiers.add(view["id"])
        if not np.isfinite(float(view["time_seconds"])):
            raise AtlasError("Prepared camera exposure times must be finite.")
        image_hash, mask_hash = digest(view["image_path"]), digest(view["keep_mask_path"])
        if "anchor_selection" in manifest and (
            image_hash != view.get("image_sha256") or mask_hash != view.get("keep_mask_sha256")
        ):
            raise AtlasError("A witnessed spatial-anchor image or mask changed.")
        identity["views"].append({"id": view["id"], "image_sha256": image_hash, "keep_mask_sha256": mask_hash})
    return manifest, identity


def _prepare_images(manifest, directory):
    directory.mkdir(parents=True, exist_ok=True)
    frames, reports = [], []
    for index, view in enumerate(manifest["views"]):
        with Image.open(view["image_path"]) as source, Image.open(view["keep_mask_path"]) as mask_source:
            size = (view["width"], view["height"])
            if source.size != size or mask_source.size != size:
                raise AtlasError("Prepared image, keep mask and camera dimensions must agree.")
            box, K = crop(*size, view["K"])
            image = source.convert("RGB").crop(box).resize((1280, 720), Image.Resampling.LANCZOS)
            mask = mask_source.convert("L").crop(box).resize((1280, 720), Image.Resampling.NEAREST)
            array = np.asarray(mask)
            if not np.isin(array, [0, 255]).all():
                raise AtlasError("Prepared masks must use 255 for retained pixels and 0 for completion.")
            if np.mean(array == 255) < 0.005:
                raise AtlasError("A prepared view retains less than 0.5 percent known street pixels.")
            image_path, mask_path = directory / f"{index:02d}-rgb.png", directory / f"{index:02d}-keep.png"
            if not image_path.exists():
                image.save(image_path)
            if not mask_path.exists():
                mask.save(mask_path)
            frames.append({"camera": camera(K, view["c2w"]), "image_path": image_path, "mask_path": mask_path})
            reports.append(
                {
                    "index": index,
                    "id": view["id"],
                    "camera": view["camera"],
                    "time_seconds": float(view["time_seconds"]),
                    "crop_ltrb": list(box),
                    "original_size": list(size),
                    "kept_fraction": float(np.mean(array == 255)),
                    "rgb_sha256": digest(image_path),
                    "keep_mask_sha256": digest(mask_path),
                }
            )
    if np.mean([row["kept_fraction"] for row in reports]) < 0.05:
        raise AtlasError("The usable views together retain less than 5 percent known street pixels.")
    save(
        directory / "receipt.json",
        {
            "mask_semantics": "255 retained, 0 regenerated; input RGB not prefilled.",
            "minimum_per_view_known_fraction": 0.005,
            "minimum_aggregate_known_fraction": 0.05,
            "low_support_view_indices": [row["index"] for row in reports if row["kept_fraction"] < 0.05],
            "views": reports,
        },
    )
    return frames


def _cleanup_preservation(frames, conditioned, outputs):
    reports = []
    for index, (frame, original) in enumerate(zip(frames, conditioned)):
        with (
            Image.open(local_asset(outputs, frame["imageAsset"])) as generated,
            Image.open(original["image_path"]) as source,
            Image.open(original["mask_path"]) as mask,
        ):
            keep = np.asarray(mask) == 255
            errors = (
                np.abs(
                    np.asarray(generated.convert("RGB"), dtype=float) - np.asarray(source.convert("RGB"), dtype=float)
                )
                / 255
            )
            reports.append(
                {
                    "index": index,
                    "outside_mask_rgb_mae": float(errors[keep].mean()),
                    "inside_mask_rgb_mae": float(errors[~keep].mean()) if (~keep).any() else None,
                }
            )
    # This is a diagnostic, not a claim that generated pixels contain no vehicles.
    return {
        "views": reports,
        "note": "Known-pixel preservation checks mask semantics. Automatic masks and generative traffic removal can miss objects.",
    }


def _splat_asset(response, quality):
    if quality == "draft":
        return response["draftSplat"]
    candidates = response.get("refinedSplats") or {}
    if isinstance(candidates, dict):
        # Atlas returns numeric resolution keys, e.g. "500000", "2000000".
        available = [
            (int(key), value) for key, value in candidates.items() if str(key).isdigit() and isinstance(value, dict)
        ]
        if available:
            return max(available, key=lambda row: row[0])[1]
    raise AtlasError("Atlas refinement returned no supported refined splat asset.")


def _result(world, receipt):
    return {
        "ply_path": world / "street.ply",
        "spz_path": world / "source.spz",
        "receipt": world / "receipt.json",
        "warnings": receipt["warnings"],
        "coordinate_frame": "Rig X-forward Y-left Z-up, metres",
        "spz_to_rig": receipt["spz_to_rig"],
    }


def build_world(
    job_dir: Path,
    prepared_manifest: Path,
    *,
    quality="draft",
    progress=lambda name, status="running", detail="": None,
    on_preview=None,
    street_recipe=None,
    _after_cleanup=None,
    _cancel_event=None,
    _prepared_cleanup=None,
):
    """Resume immutable operations after failures; never turn a retry into new billing."""
    job_dir, prepared_manifest = Path(job_dir).resolve(), Path(prepared_manifest).resolve()
    private = job_dir / "provider-private"
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(private, 0o700)
    try:
        if quality in ("hybrid", "fast"):
            from .hybrid import build_combined

            return build_combined(
                job_dir,
                prepared_manifest,
                quality=quality,
                progress=progress,
                on_preview=on_preview,
                street_recipe=street_recipe,
            )
        return _build_world(
            job_dir, prepared_manifest, quality, progress, private, _after_cleanup, _cancel_event, _prepared_cleanup
        )
    except AtlasError:
        raise
    except Exception:
        diagnostic = private / "internal-error.log"
        diagnostic.write_text(traceback.format_exc(), encoding="utf-8")
        os.chmod(diagnostic, 0o600)
        raise AtlasError(
            "World preparation could not finish. Private diagnostics and resumable operations are retained on the server."
        ) from None


def _world_context(job_dir, prepared_manifest, quality, private):
    """Retain the historical identity/start namespace for cleanup and route alike."""
    manifest, identity = _input_identity(prepared_manifest, quality)
    identity_path = private / "input-identity.json"
    if identity_path.exists() and read(identity_path) != identity:
        raise AtlasError(
            "Prepared inputs changed after this world job started. Create a new job to avoid mixing recordings."
        )
    if not identity_path.exists():
        save(identity_path, identity)
    started_path = private / "started.json"
    if not started_path.exists():
        save(started_path, {"started_utc": utc_now()})
    return manifest, identity


def _cleanup_bank(manifest, private, progress, cancel_event):
    """Exactly the existing full prepared-bank Chisel request; never builds a route."""
    client = AtlasClient(private, progress)
    client.cancel_event = cancel_event
    view_count = len(manifest["views"])
    progress("atlas_upload", "running", f"Preparing and uploading {view_count} calibrated views and static keep masks.")
    conditioned = _prepare_images(manifest, private / "conditioning")
    assets = client.upload_many([path for frame in conditioned for path in (frame["image_path"], frame["mask_path"])])
    targets = [
        {"camera": frame["camera"], "imageAsset": assets[2 * index], "maskAsset": assets[2 * index + 1]}
        for index, frame in enumerate(conditioned)
    ]
    progress("atlas_upload", "succeeded", f"{view_count} RGB photographs and their keep masks are checkpointed.")
    cleanup_policy = _cleanup_policy(private)
    cleanup_request = {
        "targetFrames": targets,
        "prompt": cleanup_policy["requested_prompt"],
        "enhancePrompt": cleanup_policy["enhance_prompt"],
        "returnDepth": True,
        "modelParameters": {"seed": 42},
    }
    cleaned_operation, cleaned_dir = client.run("atlasChisel", cleanup_request, "atlas_cleanup")
    save(
        private / "cleanup-prompt.json",
        {
            "policy": cleanup_policy,
            "requested_prompt": cleanup_request["prompt"],
            "prompt_used": cleaned_operation["response"].get("promptUsed"),
            "note": "Seed and complete requests are recorded. Prompt enhancement and hosted inference are not guaranteed bit-identical.",
        },
    )
    cleaned = cleaned_operation["response"]["frames"]
    cleanup_checks = check_frames(cleaned, [frame["camera"] for frame in conditioned], cleaned_dir)
    save(private / "cleanup-camera-depth-check.json", cleanup_checks)
    preservation = _cleanup_preservation(cleaned, conditioned, cleaned_dir)
    save(private / "cleanup-mask-preservation.json", preservation)
    return client, cleaned, preservation


def prepare_cleanup(job_dir, prepared_manifest, *, progress, cancel_event=None):
    """Prepare all original cleanup inputs for a new combined execution.

    The complete aligned bank remains available to local and Ultra distance
    completion. The returned private payload can feed the route without another
    cleanup invocation. It must never be serialized into public artifacts.
    """
    job_dir = Path(job_dir).resolve()
    private = job_dir / "provider-private"
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest, identity = _world_context(job_dir, prepared_manifest, "draft", private)
    client, cleaned, preservation = _cleanup_bank(manifest, private, progress, cancel_event)
    return {
        "job_dir": job_dir,
        "manifest": manifest,
        "identity": identity,
        "client": client,
        "cleaned": cleaned,
        "preservation": preservation,
        "actor": read(manifest["ego_actor_path"]),
    }


def _build_world(
    job_dir, prepared_manifest, quality, progress, private, after_cleanup=None, cancel_event=None, prepared_cleanup=None
):
    if quality not in ("draft", "refined"):
        raise AtlasError("Choose draft or refined world quality.")
    manifest, identity = _world_context(job_dir, prepared_manifest, quality, private)
    identity_path = private / "input-identity.json"
    world = job_dir / "world"
    receipt_path = world / "receipt.json"
    if receipt_path.exists():
        receipt = read(receipt_path)
        if all(
            (world / name).is_file() and digest(world / name) == checksum
            for name, checksum in receipt["output_sha256"].items()
        ):
            if after_cleanup:
                cleaned = read(private / "atlas_cleanup/outputs/operation.json")["response"]["frames"]
                after_cleanup(manifest, cleaned, read(manifest["ego_actor_path"]))
            progress("atlas_world", "succeeded", "Reused this job’s verified completed world; no new service request.")
            return _result(world, receipt)
        raise AtlasError("Completed world files changed or are missing. Restore the checkpoint before retrying.")
    view_count = len(manifest["views"])
    if prepared_cleanup is None:
        client, cleaned, preservation = _cleanup_bank(manifest, private, progress, cancel_event)
        actor = read(manifest["ego_actor_path"])
    else:
        if (
            prepared_cleanup["job_dir"] != Path(job_dir).resolve()
            or prepared_cleanup["identity"] != identity
            or prepared_cleanup["manifest"] != manifest
            or prepared_cleanup["client"].directory != private
        ):
            raise AtlasError("Shared cleanup does not belong to this exact route execution.")
        client, cleaned, preservation, actor = (
            prepared_cleanup[k] for k in ("client", "cleaned", "preservation", "actor")
        )
    cleanup_policy = _cleanup_policy(private)
    if after_cleanup:
        after_cleanup(manifest, cleaned, actor)
    targets = _generation_inputs(private, actor)
    indices = manifest_context_indices(manifest)
    generation_request = {
        "contextFrames": [_posed(cleaned[index]) for index in indices],
        "targetCameras": targets,
        "prompt": WORLD_PROMPT,
        "enhancePrompt": False,
        "returnDepth": True,
        "modelParameters": {"seed": 42},
    }
    saved_generation = private / "atlas_generation/request.json"
    if saved_generation.exists():
        generation_request = read(saved_generation)
    context_record = {
        "indices": indices,
        "ids": [manifest["views"][i]["id"] for i in indices],
        "policy": "Front/back at both endpoints, all six middle anchors: ten aligned RGBD contexts.",
    }
    if "anchor_selection" in manifest:
        context_record["anchor_selection"] = manifest["anchor_selection"]
    save(private / "context-selection.json", context_record)
    generation_operation, generated_dir = client.run("atlasGenerate", generation_request, "atlas_generation")
    generated = generation_operation["response"]["frames"]
    frame_checks = check_frames(generated, targets, generated_dir)
    save(private / "generation-camera-depth-check.json", frame_checks)
    splat_request = {
        "posedFrames": [_posed(frame) for frame in generated],
        "refine": quality == "refined",
        "prompt": WORLD_PROMPT,
        "enhancePrompt": False,
    }
    splat_operation, splat_dir = client.run("posedImages2Splats", splat_request, "atlas_splats")
    source_spz = local_asset(splat_dir, _splat_asset(splat_operation["response"], quality))
    progress(
        "atlas_axes", "running", "Checking the new field against its own returned cameras and depth before alignment."
    )
    cloud = read_spz(source_spz)
    rotation, axis_receipt = choose_basis(cloud, generated, generated_dir, private / "axis-validation")
    cloud = transform(cloud, rotation)
    world.mkdir(parents=True, exist_ok=True)
    partial = world / "street.ply.building"
    if partial.exists():
        partial.unlink()
    if partial.with_suffix(partial.suffix + ".partial").exists():
        partial.with_suffix(partial.suffix + ".partial").unlink()
    count = write_ply(cloud, partial)
    partial.replace(world / "street.ply")
    shutil.copyfile(source_spz, world / "source.spz")
    warnings = [
        "Static-street cleanup masks traffic, but the model can reintroduce stationary vehicles.",
        "Generative street geometry and automatic masks can leave floaters or incomplete surfaces; inspect the replay.",
        "The six-camera calibration and ground height are approximate and specific to the supported Tesla rig.",
    ]
    if read(private / "conditioning/receipt.json")["low_support_view_indices"]:
        warnings.append(
            "Some camera anchors retain less than 5 percent known pixels and rely heavily on the other views for completion."
        )
    if max(row["outside_mask_rgb_mae"] for row in preservation["views"]) > 0.08:
        warnings.append(
            "Cleanup also changed some retained pixels; private mask-preservation diagnostics are available."
        )
    finished = utc_now()
    started = read(private / "started.json")["started_utc"]
    operations = [
        read(private / stage / "timing.json") for stage in ("atlas_cleanup", "atlas_generation", "atlas_splats")
    ]
    receipt = {
        "provider": "World Labs Atlas",
        "quality": quality,
        "started_utc": started,
        "finished_utc": finished,
        "elapsed_seconds": (dt.datetime.fromisoformat(finished) - dt.datetime.fromisoformat(started)).total_seconds(),
        "input_identity_sha256": digest(identity_path),
        "schema_sha256": digest(private / "official-schema.json"),
        "cleanup_policy_version": cleanup_policy["version"],
        "cleanup_prompt_enhanced": cleanup_policy["enhance_prompt"],
        "cleanup_prompt_receipt_sha256": digest(private / "cleanup-prompt.json"),
        "target_policy_version": read(private / "target-camera-policy.json").get("version", 1),
        "operation_timings": operations,
        "source_view_count": view_count,
        "rejected_view_count": len(manifest.get("rejected_views", [])),
        "rgbd_context_count": 10,
        "generated_view_count": 32,
        "gaussians": count,
        "world_origin": manifest.get("world_origin"),
        "coordinate_frame": "Rig X-forward Y-left Z-up, metres; prepared origin already applied once.",
        "spz_to_rig": rotation.tolist(),
        "axis_score_margin": axis_receipt["score_margin"],
        "output_sha256": {name: digest(world / name) for name in ("street.ply", "source.spz")},
        "warnings": warnings,
    }
    save(receipt_path, receipt)
    progress("atlas_axes", "succeeded", "Current-output axis check passed; persistent metric street decoded.")
    progress("atlas_world", "succeeded", "World Labs street is ready for the moving Tesla replay.")
    return _result(world, receipt)
