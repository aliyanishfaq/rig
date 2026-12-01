"""Per-job metric cameras and surround targets; no recording-specific coordinates."""

from __future__ import annotations

import math
import numpy as np
from scipy.spatial.transform import Rotation

from .client import AtlasError

CAMERAS = ("front", "back", "left_pillar", "right_pillar", "left_repeater", "right_repeater")
ATLAS_FROM_RIG = np.array([[0.0, -1, 0], [0, 0, 1], [-1, 0, 0]])


def camera(K, c2w, width=1280, height=720):
    K, pose = np.asarray(K, dtype=float), np.asarray(c2w, dtype=float)
    if (
        K.shape != (3, 3)
        or pose.shape != (4, 4)
        or not np.isfinite(K).all()
        or not np.isfinite(pose).all()
        or K[0, 0] <= 0
        or K[1, 1] <= 0
        or not np.allclose(K[2], [0, 0, 1], atol=1e-8, rtol=0)
        or abs(K[0, 1]) > 1e-8
        or abs(K[1, 0]) > 1e-8
        or not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-8, rtol=0)
    ):
        raise AtlasError("Prepared camera geometry is invalid.")
    rotation = pose[:3, :3]
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-5, rtol=0) or not np.isclose(
        np.linalg.det(rotation), 1, atol=1e-5
    ):
        raise AtlasError("Prepared cameras must have proper metric rigid poses.")
    return {
        "extrinsics": {
            "position": (ATLAS_FROM_RIG @ pose[:3, 3]).tolist(),
            "quaternion": Rotation.from_matrix(ATLAS_FROM_RIG @ rotation).as_quat().tolist(),
            "coordinateSystem": "rdf",
        },
        "intrinsics": {
            "width": width,
            "height": height,
            "fx": float(K[0, 0]),
            "fy": float(K[1, 1]),
            "cx": float(K[0, 2]),
            "cy": float(K[1, 2]),
        },
    }


def crop(width, height, K):
    cropped_width = min(width // 16, height // 9) * 16
    cropped_height = cropped_width // 16 * 9
    if cropped_width < 16:
        raise AtlasError("Prepared photographs are too small.")
    left, top = (width - cropped_width) // 2, (height - cropped_height) // 2
    adjusted = np.asarray(K, dtype=float).copy()
    adjusted[0, 2] -= left
    adjusted[1, 2] -= top
    adjusted[0] *= 1280 / cropped_width
    adjusted[1] *= 720 / cropped_height
    return (left, top, left + cropped_width, top + cropped_height), adjusted


def pose_at_heading(position, yaw, elevation=-5):
    elevation = math.radians(elevation)
    forward = np.array([math.cos(yaw) * math.cos(elevation), math.sin(yaw) * math.cos(elevation), math.sin(elevation)])
    right = np.array([math.sin(yaw), -math.cos(yaw), 0.0])
    pose = np.eye(4)
    pose[:3, :3] = np.column_stack((right, np.cross(forward, right), forward))
    pose[:3, 3] = position
    return pose


def pose_looking_at(position, target):
    forward = np.asarray(target, dtype=float) - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0.0, 0.0, 1.0])
    right /= np.linalg.norm(right)
    pose = np.eye(4)
    pose[:3, :3] = np.column_stack((right, np.cross(forward, right), forward))
    pose[:3, 3] = position
    return pose


def target_cameras(actor, *, policy_version=2):
    if policy_version not in (1, 2):
        raise AtlasError("Unsupported saved target-camera policy version.")
    samples = actor.get("samples", [])
    times = np.array([s["t"] for s in samples], dtype=float)
    positions = np.array([s["position"] for s in samples], dtype=float)
    yaw = np.unwrap(np.array([s["yaw"] for s in samples], dtype=float))
    if (
        len(samples) < 2
        or positions.shape != (len(samples), 3)
        or not np.isfinite(positions).all()
        or not np.isfinite(times).all()
        or not np.isfinite(yaw).all()
        or np.any(np.diff(times) <= 0)
    ):
        raise AtlasError("The recording vehicle needs a finite, increasing metric trajectory.")
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(positions[:, :2], axis=0), axis=1))]
    centers, headings = [], []
    if distance[-1] < 0.5:
        middle = len(samples) // 2
        forward = np.array([math.cos(yaw[middle]), math.sin(yaw[middle]), 0])
        left = np.array([-forward[1], forward[0], 0])
        centers = [positions[middle] + offset for offset in [-forward, forward, -left, left]]
        headings = [yaw[middle]] * 4
        policy = "Stationary capture: four one-metre local offsets around its middle recording-car pose."
    else:
        for d in np.linspace(0, distance[-1], 4):
            centers.append(np.array([np.interp(d, distance, positions[:, axis]) for axis in range(3)]))
            headings.append(float(np.interp(d, distance, yaw)))
        policy = "Four uniformly spaced arc-length stations on this recording-car trajectory."
    focal = 1280 / (2 * math.tan(math.radians(85) / 2))
    K = np.array([[focal, 0, 640], [0, focal, 360], [0, 0, 1.0]])
    targets, records = [], []
    for station, (center, heading) in enumerate(zip(centers, headings)):
        for direction in range(6):
            position = np.array(center) + [0, 0, 1.6]
            pose = pose_at_heading(position, heading + math.radians(direction * 60))
            targets.append(camera(K, pose))
            records.append(
                {
                    "station": station,
                    "role": "surround",
                    "rig_c2w": pose.tolist(),
                    "ground_position": np.asarray(center).tolist(),
                }
            )
    for station, (center, heading) in enumerate(zip(centers, headings)):
        if policy_version == 1:
            left = np.array([-math.sin(heading), math.cos(heading), 0])
            for side, angle in [(1, 0), (-1, math.pi)]:
                position = np.asarray(center) + left * side * 1.25 + [0, 0, 2.0]
                pose = pose_at_heading(position, heading + angle, elevation=-8)
                targets.append(camera(K, pose))
                records.append(
                    {
                        "station": station,
                        "role": "lateral_support",
                        "rig_c2w": pose.tolist(),
                        "ground_position": np.asarray(center).tolist(),
                    }
                )
        else:
            # Match the replay camera, not a lower and narrower proxy viewpoint.
            focal = 720 / (2 * math.tan(math.radians(65) / 2))
            chase_K = np.array([[focal, 0, 640], [0, focal, 360], [0, 0, 1.0]])
            yaw_rotation = Rotation.from_euler("z", heading).as_matrix()
            body = positions[len(samples) // 2] if distance[-1] < 0.5 else np.asarray(center)
            target = body + [0, 0, 0.72]
            for role, offset in [("chase", [-7.5, -0.25, 3.2]), ("quarter_orbit", [0.25, -7.5, 3.2])]:
                position = body + yaw_rotation @ np.array(offset)
                pose = pose_looking_at(position, target)
                targets.append(camera(chase_K, pose))
                records.append(
                    {
                        "station": station,
                        "role": role,
                        "rig_c2w": pose.tolist(),
                        "ground_position": body.tolist(),
                        "body_relative_eye": offset,
                        "body_relative_target": [0, 0, 0.72],
                        "vertical_fov_degrees": 65,
                    }
                )
    return targets, {
        "version": policy_version,
        "policy": policy,
        "route_length_m": float(distance[-1]),
        "targets": records,
        "note": "Positions already use the prepared Rig world. No additional origin translation or fixed recording-specific coordinates.",
    }


def context_indices(views):
    grouped = {
        name: sorted([i for i, v in enumerate(views) if v["camera"] == name], key=lambda i: views[i]["time_seconds"])
        for name in CAMERAS
    }
    if (
        not 10 <= len(views) <= 18
        or sum(map(len, grouped.values())) != len(views)
        or any(not 1 <= len(indices) <= 3 for indices in grouped.values())
        or any(len(grouped[name]) != 3 for name in ("front", "back"))
    ):
        raise AtlasError(
            "Atlas needs all three usable front/back anchors and a usable middle anchor from each other camera role."
        )
    for indices in grouped.values():
        if any(views[b]["time_seconds"] <= views[a]["time_seconds"] for a, b in zip(indices, indices[1:])):
            raise AtlasError("Prepared camera anchor exposures must have distinct increasing times.")
    middle_time = (min(v["time_seconds"] for v in views) + max(v["time_seconds"] for v in views)) / 2
    middle = [min(grouped[name], key=lambda i: abs(views[i]["time_seconds"] - middle_time)) for name in CAMERAS]
    span = max(v["time_seconds"] for v in views) - min(v["time_seconds"] for v in views)
    if any(abs(views[index]["time_seconds"] - middle_time) > max(0.25, span * 0.1) for index in middle):
        raise AtlasError(
            "A camera has no usable middle anchor; this route cannot supply all six aligned middle contexts."
        )
    return [grouped["front"][0], grouped["back"][0], *middle, grouped["front"][2], grouped["back"][2]]


def manifest_context_indices(manifest):
    """Legacy time-midpoint banks or an explicit, witnessed distance bank."""
    if "anchor_selection" not in manifest:
        return context_indices(manifest["views"])
    from ..processing.anchor import explicit_context_indices

    try:
        return explicit_context_indices(manifest["views"], manifest["anchor_selection"])
    except (KeyError, TypeError, ValueError) as error:
        raise AtlasError("Invalid spatial source bank: " + str(error)) from error
