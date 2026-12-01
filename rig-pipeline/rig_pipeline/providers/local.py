"""Trajectory-centered local street completion, preserving a single metric frame."""

from __future__ import annotations

import copy
import math
import shutil
import numpy as np

from .client import AtlasError, digest, local_asset, read, save, utc_now
from .geometry import ATLAS_FROM_RIG, camera, manifest_context_indices, pose_at_heading
from .axes import check_frames, choose_basis
from .spz import read_spz, transform, write_ply


def local_camera_bank(manifest, cleaned, actor):
    indices = manifest_context_indices(manifest)[2:8]
    if len(cleaned) != len(manifest["views"]):
        raise AtlasError("Local completion needs this job’s aligned cleaned camera bank.")
    centers = np.array([manifest["views"][i]["c2w"] for i in indices], dtype=float)[:, :3, 3]
    centroid = centers.mean(axis=0)
    times = np.array([sample["t"] for sample in actor["samples"]], dtype=float)
    positions = np.array([sample["position"] for sample in actor["samples"]], dtype=float)
    headings = np.unwrap([sample["yaw"] for sample in actor["samples"]])
    anchor_time = float(np.median([manifest["views"][i]["time_seconds"] for i in indices]))
    body = np.array([np.interp(anchor_time, times, positions[:, axis]) for axis in range(3)])
    heading = float(np.interp(anchor_time, times, headings))
    forward = np.array([math.cos(heading), math.sin(heading), 0.0])
    left = np.array([-forward[1], forward[0], 0.0])
    contexts = []
    for index in indices:
        source = cleaned[index]
        posed = copy.deepcopy(source["camera"])
        posed["extrinsics"]["position"] = (
            np.array(posed["extrinsics"]["position"]) - ATLAS_FROM_RIG @ centroid
        ).tolist()
        contexts.append({"camera": posed, "imageAsset": {"assetId": source["imageAsset"]["assetId"]}})
    focal = 1280 / (2 * math.tan(math.radians(85) / 2))
    K = np.array([[focal, 0, 640], [0, focal, 360], [0, 0, 1.0]])
    banks = []
    for offset in [-forward, forward]:
        position = centroid + offset
        position[2] = body[2] + 1.6
        banks.append((position, -5))
    banks.append((centroid + left * 1.5 + [0, 0, 2.8], -16))
    targets, originals = [], []
    for position, elevation in banks:
        for direction in range(6):
            original = pose_at_heading(position, heading + math.radians(direction * 60), elevation)
            centered = original.copy()
            centered[:3, 3] -= centroid
            targets.append({"camera": camera(K, centered)})
            originals.append(original.tolist())
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(positions[:, :2], axis=0), axis=1))]
    anchor_s = float(np.interp(anchor_time, times, distance))
    first_s, last_s = float(distance[0]), float(distance[-1])
    policy = {
        "version": 1,
        "context_indices": indices,
        "anchor_time_seconds": anchor_time,
        "anchor_arclength_m": anchor_s,
        "route_length_m": last_s,
        "local_centroid_rig": centroid.tolist(),
        "translation_application_count": 1,
        "heading_radians": heading,
        "body_ground_position": body.tolist(),
        "target_rig_c2w": originals,
        "support_interval_arclength_m": [(first_s + anchor_s) / 2, (anchor_s + last_s) / 2],
        "note": "Six actual middle camera centers share one translation. Gaussian centers and generated cameras are translated back once; scale and covariance are unchanged.",
    }
    if "anchor_selection" in manifest:
        policy.update(
            anchor_policy="distance_midpoint_v1",
            context_view_ids=[manifest["views"][i]["id"] for i in indices],
            context_source_witnesses=[
                {
                    k: manifest["views"][i][k]
                    for k in (
                        "id",
                        "camera",
                        "source_tick",
                        "source_frame_index",
                        "source_pts_seconds",
                        "time_seconds",
                        "image_sha256",
                        "K",
                        "c2w",
                    )
                }
                for i in indices
            ],
            anchor_selection=manifest["anchor_selection"],
        )
    return contexts, targets, policy


def generate_local(client, manifest, cleaned, actor, prompt):
    contexts, targets, policy = local_camera_bank(manifest, cleaned, actor)
    policy_path = client.directory / "local-camera-policy.json"
    if policy_path.exists() and read(policy_path) != policy:
        raise AtlasError("Local camera policy changed after this job started.")
    save(policy_path, policy)
    request = {
        "contextFrames": contexts,
        "targetFrames": targets,
        "prompt": prompt,
        "enhancePrompt": False,
        "returnDepth": True,
        "modelParameters": {"seed": 42},
    }
    operation, directory = client.run("atlasChisel", request, "atlas_local_generation")
    frames = operation["response"]["frames"]
    checks = check_frames(frames, [target["camera"] for target in targets], directory)
    save(client.directory / "local-camera-depth-check.json", checks)
    return frames, directory, policy


def build_local_splats(client, frames, generated_dir, policy, prompt, *, refined=False):
    from .atlas import _posed, _splat_asset

    quality = "refined" if refined else "draft"
    stage = "atlas_local_" + quality
    destination = client.directory.parent / ("local-" + quality)
    receipt_path = destination / "receipt.json"
    if receipt_path.exists():
        receipt = read(receipt_path)
        if all(
            (destination / name).is_file() and digest(destination / name) == value
            for name, value in receipt["output_sha256"].items()
        ):
            return {
                "id": "local-" + quality,
                "name": "Local " + quality,
                "ply_path": destination / "street.ply",
                "spz_path": destination / "source.spz",
                "receipt": receipt_path,
            }
        raise AtlasError("A completed local street file changed or is missing.")
    request = {
        "posedFrames": [_posed(frame) for frame in frames],
        "refine": refined,
        "prompt": prompt,
        "enhancePrompt": False,
    }
    operation, directory = client.run("posedImages2Splats", request, stage)
    source = local_asset(directory, _splat_asset(operation["response"], quality))
    cloud = read_spz(source)
    rotation, axis_receipt = choose_basis(cloud, frames, generated_dir, client.directory / (stage + "-axes"))
    cloud = transform(cloud, rotation)
    centroid = np.array(policy["local_centroid_rig"])
    cloud["xyz"] = cloud["xyz"] + centroid
    destination.mkdir(parents=True, exist_ok=True)
    temporary = destination / "street.building.ply"
    for path in [temporary, temporary.with_suffix(".ply.partial")]:
        if path.exists():
            path.unlink()
    count = write_ply(cloud, temporary)
    temporary.replace(destination / "street.ply")
    shutil.copyfile(source, destination / "source.spz")
    receipt = {
        "created_utc": utc_now(),
        "quality": quality,
        "gaussians": count,
        "camera_policy_sha256": digest(client.directory / "local-camera-policy.json"),
        "operation_timing": read(client.directory / stage / "timing.json"),
        "spz_to_local_rig": rotation.tolist(),
        "world_translation_rig": centroid.tolist(),
        "translation_application_count": 1,
        "axis_score_margin": axis_receipt["score_margin"],
        "coordinate_frame": "Original prepared Rig world. No scale fitting; covariance orientation preserved.",
        "output_sha256": {name: digest(destination / name) for name in ("street.ply", "source.spz")},
    }
    save(receipt_path, receipt)
    client.progress(
        stage + "_axes", "succeeded", "Local street axes validated and restored to the shared metric world."
    )
    return {
        "id": "local-" + quality,
        "name": "Local " + quality,
        "ply_path": destination / "street.ply",
        "spz_path": destination / "source.spz",
        "receipt": receipt_path,
    }
