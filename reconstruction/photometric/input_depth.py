"""Densify seed points using independent train-image depths with multi-view support."""

import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from depth_alignment import evaluate_depth, fit_inverse_depth
from input_geometry import project


def depths_for_training(sequence, train, anchors, metadata):
    accepted, stats = {}, {}
    for i, view in enumerate(train):
        src = next(
            v
            for v in metadata["cameras"][view.info["camera"]]["frames"]
            if v["sample_id"] == view.info["sample"]
        )
        h, w = src["height"], src["width"]
        q = np.fromfile(sequence / "depth-preview" / src["depth"], dtype="<f4").reshape(
            h, w
        )
        sample_map = (view.native_map + 0.5) * np.float32(
            [w / view.lens.width, h / view.lens.height]
        ) - 0.5
        q = cv2.remap(q, sample_map, None, cv2.INTER_LINEAR)
        if len(anchors[i]) < 40:
            stats[view.info["id"]] = {
                "accepted": False,
                "reason": "fewer than 40 train-track anchors",
            }
            continue
        uv, xyz = zip(*anchors[i])
        x, y = np.floor(uv).astype(int).T
        _, z = project(view, np.asarray(xyz))
        try:
            fit = fit_inverse_depth(q[y, x], z)
        except ValueError as exc:
            stats[view.info["id"]] = {"accepted": False, "reason": str(exc)}
            continue
        depth = evaluate_depth(q, fit)
        depth[
            (depth < max(0.8, fit["minimum_depth"]))
            | (depth > min(110.0, fit["maximum_depth"]))
            | (~view.mask)
        ] = np.nan
        accepted[i] = depth
        stats[view.info["id"]] = {
            "accepted": True,
            "anchors": fit["anchors"],
            "median_withheld_relative_error": fit[
                "median_withheld_relative_depth_error"
            ],
        }
    return accepted, stats


def add_supported_points(train, depths):
    xyz_all, rgb_all, plane_all = [], [], []
    for i, src in enumerate(train):
        y, x = np.nonzero(src.mask[::5, ::5])
        y *= 5
        x *= 5
        rays = np.column_stack(
            (
                (x + 0.5 - src.K[0, 2]) / src.K[0, 0],
                (y + 0.5 - src.K[1, 2]) / src.K[1, 1],
                np.ones(len(x)),
            )
        )
        with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
            rays = rays @ src.pose[:3, :3].T
        if not np.isfinite(rays).all():
            raise ValueError("Nonfinite world rays")
        road = src.labels[y, x] == 0
        z = depths[i][y, x].copy() if i in depths else np.full(len(x), np.nan)
        road_valid = road & (rays[:, 2] < -0.04)
        z[road] = np.nan
        z[road_valid] = -src.pose[2, 3] / rays[road_valid, 2]
        valid = np.isfinite(z) & (z > 0.8) & (z < 100.0)
        z, rays, road, x, y = z[valid], rays[valid], road[valid], x[valid], y[valid]
        world = src.pose[:3, 3] + rays * z[:, None]
        rgb = src.rgb[y, x]
        labels = src.labels[y, x]
        supported = np.zeros(len(world), dtype=bool)
        neighbors = sorted(
            (
                j
                for j, v in enumerate(train)
                if j != i
                and v.info["camera"] == src.info["camera"]
                and np.linalg.norm(v.pose[:3, 3] - src.pose[:3, 3]) > 0.5
            ),
            key=lambda j: abs(train[j].info["sample"] - src.info["sample"]),
        )[:4]
        for j in neighbors:
            other = train[j]
            uv, d = project(other, world)
            valid = np.isfinite(uv).all(1) & (d > 0.5) & (d < 110) & (~supported)
            valid &= (
                (uv[:, 0] >= 0)
                & (uv[:, 0] < other.rgb.shape[1])
                & (uv[:, 1] >= 0)
                & (uv[:, 1] < other.rgb.shape[0])
            )
            k = np.flatnonzero(valid)
            xx, yy = np.floor(uv[k]).astype(int).T
            kd = depths[j][yy, xx] if j in depths else np.full(len(k), np.nan)
            depth_agrees = np.abs(kd - d[k]) < (0.25 + 0.10 * d[k])
            class_agrees = labels[k] == other.labels[yy, xx]
            color_agrees = np.abs(rgb[k].astype(float) - other.rgb[yy, xx]).mean(1) < 26
            # A separate view must see compatible semantic color. Above road it must also agree in depth.
            accepted = (
                other.mask[yy, xx]
                & class_agrees
                & color_agrees
                & (road[k] | depth_agrees)
            )
            supported[k[accepted]] = True
        xyz_all.append(world[supported])
        rgb_all.append(rgb[supported])
        plane_all.append(road[supported])
    xyz = np.concatenate(xyz_all)
    rgb = np.concatenate(rgb_all)
    road = np.concatenate(plane_all)
    # One sample per 7 cm voxel to avoid over-weighting repeatedly observed road near cameras.
    _, keep = np.unique(
        np.floor(xyz / 0.07).astype(np.int64), axis=0, return_index=True
    )
    if len(keep) > 205000:
        keep = np.random.default_rng(183).choice(keep, 205000, replace=False)
    return xyz[keep], rgb[keep], road[keep]
