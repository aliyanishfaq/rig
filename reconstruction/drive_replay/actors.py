"""Associate rectified vehicle masks and estimate motion independently of the background."""

import json
from collections import defaultdict

import cv2
import numpy as np
from car_association import CameraTracker
from sequence import CAMERAS
from traffic.associate import group_tracks
from traffic.observations import Observation
from traffic.trajectory import contiguous_runs, fit_trajectory


def metric_depth(predictions, cam, tick, adapter):
    image = cv2.imread(str(predictions / cam / f"{tick:03}.png"), cv2.IMREAD_UNCHANGED)
    if image is None or image.dtype != np.uint16:
        raise ValueError(f"Missing metric depth for {cam}/{tick}")
    depth = image.astype(np.float32) * 0.01
    if adapter["selected"]:
        i = adapter["camera_order"].index(cam)
        depth *= np.exp(
            adapter["bias"][i]
            + adapter["slope"][i] * np.log(np.maximum(depth, 0.1) / 15)
        )
    return depth


def local_observation(item, path, depth, pose, K, t, cam):
    polygon = np.asarray(item["polygon"], np.int32)
    mask = np.zeros(depth.shape, np.uint8)
    cv2.fillPoly(mask, [polygon], 1)
    y, x = np.nonzero(mask)
    if len(x) < 65:
        return None
    sample = np.array([np.median(x), np.median(y), 1.0])
    ray = pose[:3, :3] @ np.linalg.solve(K, sample)
    z = float(np.median(depth[y, x]))
    if not 1.2 < z < 65:
        return None
    position = pose[:3, 3] + z * ray
    bottom = y >= np.quantile(y, 0.94)
    contact = np.array([np.median(x[bottom]), np.quantile(y, 0.99)])
    down = pose[:3, :3] @ np.linalg.solve(K, np.r_[contact, 1.0])
    if down[2] < -0.035 and y.max() < depth.shape[0] - 3:
        ground_z = -pose[2, 3] / down[2]
        if 0.65 < ground_z / z < 1.55:
            position[:2] = (
                0.5 * position[:2] + 0.5 * (pose[:3, 3] + ground_z * down)[:2]
            )
    position[2] = 0.0
    return Observation(
        t,
        cam,
        item["track_id"],
        item["class_name"],
        path,
        np.asarray(item["bbox"]),
        polygon,
        item["confidence"],
        contact,
        position,
        z,
        float(z * np.ptp(x) / K[0, 0]),
        len(x),
        (depth.shape[1], depth.shape[0]),
    )


def add_motion(poses):
    times = np.asarray([p["t"] for p in poses])
    points = np.asarray([p["position"] for p in poses])
    speeds = []
    for indices in contiguous_runs(times):
        if len(indices) < 3:
            continue
        xy = points[indices, :2]
        t = times[indices]
        velocity = np.gradient(xy, t, axis=0)
        # A velocity direction is useful only for tracks whose displacement
        # is sustained relative to range noise. Unresolved headings stay fixed.
        gap = t[-1] - t[0]
        delta = np.linalg.norm(
            np.median(xy[-min(3, len(t)) :], axis=0)
            - np.median(xy[: min(3, len(t))], axis=0)
        )
        trend = delta / max(gap, 0.25)
        speeds.append((gap, trend))
        yaw = np.unwrap(np.arctan2(velocity[:, 1], velocity[:, 0]))
        if gap >= 1.5 and trend > 1.25:
            smooth = np.convolve(
                np.pad(yaw, (2, 2), mode="edge"), np.ones(5) / 5, mode="valid"
            )
        else:
            smooth = np.zeros_like(t)
        for i, angle in zip(indices, smooth):
            poses[i]["yaw"] = float(angle)
    longest = max(speeds, default=(0.0, 0.0))
    return {
        "motion_supported": bool(longest[0] >= 1.5 and longest[1] > 1.25),
        "longest_continuous_seconds": float(longest[0]),
        "displacement_speed_mps": float(longest[1]),
    }


def build_tracks(folder, predictions, rig, adapter, cameras=CAMERAS):
    observations = defaultdict(list)
    detections = {}
    for cam in cameras:
        tracker = CameraTracker(cam)
        detections[cam] = {}
        found = json.loads((predictions / cam / "instances.json").read_text())
        camera = rig["cameras"][cam]
        K = np.asarray(camera["K"])
        poses = {r["tick"]: np.array(r["c2w"]) for r in camera["frames"]}
        for index, tick in enumerate(rig["context_ticks"]):
            path = folder / "inputs" / cam / f"{tick:03}.jpg"
            image = cv2.imread(str(path))
            raw = found[f"{tick:03}"]
            linked = tracker.step(index, image, raw)
            # Every detected vehicle is excluded from the static map, including
            # detections without enough evidence to start a track.
            by_polygon = {
                tuple(map(tuple, d["polygon"])): d["track_id"] for d in linked
            }
            detections[cam][tick] = [
                dict(d, track_id=by_polygon.get(tuple(map(tuple, d["polygon"]))))
                for d in raw
            ]
            depth = metric_depth(predictions, cam, tick, adapter)
            for detection in linked:
                obs = local_observation(
                    detection, path, depth, poses[tick], K, tick / rig["tick_hz"], cam
                )
                if obs is not None:
                    observations[obs.identifier].append(obs)
    eligible = {k: v for k, v in observations.items() if len(v) >= 3}
    groups, joins = group_tracks(eligible, 1.3)
    models = []
    for group in groups:
        items = [o for k in group for o in eligible[k]]
        poses, _ = fit_trajectory(items, 1.3)
        if len(poses) < 3:
            continue
        details = add_motion(poses)
        best = max(items, key=lambda o: o.area * o.confidence)
        models.append(
            {
                "id": len(models) + 1,
                "sources": list(group),
                "cameras": sorted({o.camera for o in items}),
                "poses": poses,
                "reference": {"t": best.time, "camera": best.camera},
                "observation_count": len(items),
                **details,
            }
        )
    return models, joins, detections


def track_pose(track, t):
    samples = track["poses"]
    times = track.get("_times")
    if times is None:
        times = np.array([p["t"] for p in samples])
        track["_times"] = times
    i = int(np.searchsorted(times, t))
    if i < len(times) and abs(times[i] - t) < 1.0e-7:
        p = samples[i]
        return np.array(p["position"]), p.get("yaw", 0.0)
    if i == 0 or i == len(times) or times[i] - times[i - 1] > 0.5:
        return None
    a, b = samples[i - 1], samples[i]
    alpha = (t - times[i - 1]) / (times[i] - times[i - 1])
    y0, y1 = a.get("yaw", 0.0), b.get("yaw", 0.0)
    return (1 - alpha) * np.array(a["position"]) + alpha * np.array(
        b["position"]
    ), y0 + alpha * np.arctan2(np.sin(y1 - y0), np.cos(y1 - y0))
