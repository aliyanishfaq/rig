"""Resolve each new SPZ basis against that operation's generated cameras/RGBD."""

from __future__ import annotations

import itertools
import os

os.environ["OPENCV_IO_ENABLE_OPENEXR"] = "1"
import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial.transform import Rotation
from .client import AtlasError, local_asset, save
from .geometry import ATLAS_FROM_RIG


def depth_image(path):
    depth = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if depth is None:
        raise AtlasError("The server cannot decode the Atlas EXR depth output.")
    return depth[:, :, 0] if depth.ndim == 3 else depth


def check_frames(frames, requested, directory):
    if len(frames) != len(requested):
        raise AtlasError("Atlas returned an unexpected number of posed images.")
    reports = []
    for index, (frame, expected) in enumerate(zip(frames, requested)):
        actual = frame["camera"]
        a, b = actual["extrinsics"], expected["extrinsics"]
        k, k0 = actual["intrinsics"], expected["intrinsics"]
        position = float(np.linalg.norm(np.asarray(a["position"]) - b["position"]))
        orientation = float(
            np.max(
                np.abs(
                    Rotation.from_quat(a["quaternion"]).as_matrix() - Rotation.from_quat(b["quaternion"]).as_matrix()
                )
            )
        )
        intrinsics = max(abs(k[n] - k0[n]) for n in ("fx", "fy", "cx", "cy", "width", "height"))
        if position > 1e-4 or orientation > 1e-5 or intrinsics > 1e-4 or a.get("coordinateSystem") != "rdf":
            raise AtlasError(
                "Atlas changed a supplied metric camera; its street cannot safely align with the recording vehicle."
            )
        image_path = local_asset(directory, frame["imageAsset"])
        depth_path = local_asset(directory, frame["depth"]["depthAsset"])
        with Image.open(image_path) as image:
            if image.size != (k["width"], k["height"]):
                raise AtlasError("Atlas RGB dimensions disagree with its camera.")
            brightness = float(np.asarray(image.convert("RGB"), dtype=float).mean() / 255)
        depth = depth_image(depth_path)
        if depth.shape != (k["height"], k["width"]):
            raise AtlasError("Atlas RGB and depth grids do not match.")
        valid = np.isfinite(depth) & (depth > 0.2) & (depth < 200)
        reports.append(
            {
                "index": index,
                "position_difference_m": position,
                "rotation_max_difference": orientation,
                "intrinsics_max_difference": float(intrinsics),
                "rgb_mean": brightness,
                "finite_depth_fraction_0_2_to_200m": float(valid.mean()),
            }
        )
    if sum(row["rgb_mean"] < 0.003 for row in reports) > len(reports) // 2:
        raise AtlasError("Atlas returned mostly empty photographs; this generation is not a usable street.")
    if sum(row["finite_depth_fraction_0_2_to_200m"] for row in reports) / len(reports) < 0.005:
        raise AtlasError("Atlas returned too little finite depth to validate its street coordinates.")
    return reports


def choose_basis(cloud, frames, directory, output, *, max_points=120000):
    """Test 24 proper axis permutations. Never silently fall back to a previous run."""
    output.mkdir(parents=True, exist_ok=True)
    keep = np.flatnonzero(cloud["alpha"] > 0.45)
    if len(keep) < 100:
        raise AtlasError("Atlas field has too few visible Gaussians to validate its coordinate basis.")
    if len(keep) > max_points:
        keep = np.random.default_rng(42).choice(keep, max_points, replace=False)
    xyz = cloud["xyz"][keep]
    rgb = np.clip(cloud["color_sh0"][keep] * 0.28209479177387814 + 0.5, 0, 1)
    width, height = 240, 135
    views = []
    indices = np.unique(np.linspace(0, len(frames) - 1, 6).round().astype(int)).tolist()
    for index in indices:
        frame = frames[index]
        k, ext = frame["camera"]["intrinsics"], frame["camera"]["extrinsics"]
        K = np.array(
            [
                [k["fx"] * width / k["width"], 0, k["cx"] * width / k["width"]],
                [0, k["fy"] * height / k["height"], k["cy"] * height / k["height"]],
                [0, 0, 1.0],
            ]
        )
        with Image.open(local_asset(directory, frame["imageAsset"])) as image:
            target = (
                np.asarray(image.convert("RGB").resize((width, height), Image.Resampling.LANCZOS), dtype=float) / 255
            )
        depth = cv2.resize(
            depth_image(local_asset(directory, frame["depth"]["depthAsset"])),
            (width, height),
            interpolation=cv2.INTER_NEAREST,
        )
        views.append(
            (index, K, Rotation.from_quat(ext["quaternion"]).as_matrix(), np.array(ext["position"]), target, depth)
        )

    def render(basis, view):
        _, K, rotation, center, target, depth = view
        points = np.einsum("ni,ij->nj", np.einsum("ni,ji->nj", xyz, basis) - center, rotation)
        front = points[:, 2] > 0.2
        points, colors = points[front], rgb[front]
        q = np.einsum("ni,ji->nj", points, K)
        uv = np.rint(q[:, :2] / points[:, 2, None] - 0.5).astype("i4")
        inside = (uv[:, 0] >= 0) & (uv[:, 0] < width) & (uv[:, 1] >= 0) & (uv[:, 1] < height)
        uv, z, colors = uv[inside], points[inside, 2], colors[inside]
        pixels = uv[:, 1] * width + uv[:, 0]
        order = np.lexsort((z, pixels))
        pixels = pixels[order]
        first = np.r_[True, pixels[1:] != pixels[:-1]] if len(pixels) else np.zeros(0, bool)
        selected, pixels = order[first], pixels[first]
        result, depths = np.zeros((height * width, 3)), np.full(height * width, np.nan)
        result[pixels], depths[pixels] = colors[selected], z[selected]
        visible = np.isfinite(depths)
        common = visible & np.isfinite(depth.ravel()) & (depth.ravel() > 0.2) & (depth.ravel() < 200)
        mae = float(np.abs(result[visible] - target.reshape(-1, 3)[visible]).mean()) if visible.any() else 1.0
        depth_error = (
            float(np.median(np.abs(depths[common] - depth.ravel()[common]) / depth.ravel()[common]))
            if common.any()
            else 100.0
        )
        return result.reshape(height, width, 3), mae, depth_error, float(visible.mean()), float(common.mean())

    candidates = []
    for permutation in itertools.permutations(range(3)):
        for signs in itertools.product([-1, 1], repeat=3):
            basis = np.eye(3)[list(permutation)] * np.array(signs)[:, None]
            if np.linalg.det(basis) < 0:
                continue
            metrics = [render(basis, view)[1:] for view in views]
            rgb_error, depth_error, coverage, depth_coverage = np.mean(metrics, axis=0).tolist()
            score = rgb_error + min(depth_error, 4) * 0.1
            candidates.append(
                {
                    "spz_to_atlas_world": basis.tolist(),
                    "rgb_mae": rgb_error,
                    "relative_depth_error": depth_error,
                    "coverage": coverage,
                    "depth_coverage": depth_coverage,
                    "score": score,
                }
            )
    candidates.sort(key=lambda item: item["score"])
    best = candidates[0]
    margin = candidates[1]["score"] - best["score"]
    valid = (
        best["coverage"] >= 0.02
        and best["depth_coverage"] >= 0.005
        and best["relative_depth_error"] < 2
        and margin >= 0.008
    )
    raw_to_rig = ATLAS_FROM_RIG.T @ np.array(best["spz_to_atlas_world"])
    receipt = {
        "accepted": bool(valid),
        "candidate_count": len(candidates),
        "sampled_points": len(keep),
        "view_indices": indices,
        "score_margin": margin,
        "spz_to_rig": raw_to_rig.tolist(),
        "candidates": candidates,
        "interpretation": "Coordinate-basis diagnostic against generated RGBD, not a held-out real-image accuracy metric.",
    }
    save(output / "axis-check.json", receipt)
    sheet = Image.new("RGB", (width * 3, (height + 24) * len(views)), (20, 24, 28))
    draw = ImageDraw.Draw(sheet)
    for row, view in enumerate(views):
        sheet.paste(Image.fromarray((view[4] * 255).astype("u1")), (0, row * (height + 24) + 24))
        draw.text((4, row * (height + 24) + 4), f"Generated view {view[0]}", fill="white")
        for rank, candidate in enumerate(candidates[:2], 1):
            projected, mae, error, _, _ = render(np.array(candidate["spz_to_atlas_world"]), view)
            sheet.paste(Image.fromarray((projected * 255).astype("u1")), (rank * width, row * (height + 24) + 24))
            draw.text(
                (rank * width + 4, row * (height + 24) + 4),
                f"Basis {rank}: RGB {mae:.2f}, depth {error:.2f}",
                fill="white",
            )
    sheet.save(output / "axis-contact.jpg", quality=90)
    if not valid:
        raise AtlasError(
            "The new world coordinate basis is ambiguous against its RGB and depth. Private diagnostic views are saved; no misaligned replay was published."
        )
    return raw_to_rig, receipt
