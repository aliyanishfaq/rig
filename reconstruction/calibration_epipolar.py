"""Independently score a frozen sensor rig on fresh same-time camera pairs."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pycolmap


def epipolar_errors(camera_a, camera_b, b_from_a, xy_a, xy_b):
    """Symmetric larger first-order pixel-to-epipolar-curve distance, in raw pixels."""

    def rays(camera, xy):
        return np.column_stack((camera.cam_from_img(xy), np.ones(len(xy))))

    left, right = rays(camera_a, xy_a), rays(camera_b, xy_b)
    rotated = left @ b_from_a.rotation.matrix().T
    normals_b = np.cross(b_from_a.translation, rotated)
    normals_a = np.cross(right, b_from_a.translation) @ b_from_a.rotation.matrix()
    constraint = np.einsum("ni,ni->n", right, normals_b)

    def pixel_gradient(camera, xy, normals):
        steps = 0.1 * np.eye(2)
        components = [
            np.einsum(
                "ni,ni->n", (rays(camera, xy + d) - rays(camera, xy - d)) / 0.2, normals
            )
            for d in steps
        ]
        return np.hypot(*components)

    gradient = np.minimum(
        pixel_gradient(camera_a, xy_a, normals_a),
        pixel_gradient(camera_b, xy_b, normals_b),
    )
    with np.errstate(invalid="ignore", divide="ignore"):
        error = np.abs(constraint) / gradient
    return np.where(np.isfinite(error), error, np.inf)


def summary(errors):
    values = np.concatenate(errors)
    finite = values[np.isfinite(values)]
    return {
        "matches": len(values),
        "pair_comparisons": len(errors),
        "within_3_pixels": int(np.sum(values <= 3)),
        "fraction_within_3_pixels": float(np.mean(values <= 3)),
        "median_pixels": float(np.median(finite)) if len(finite) else None,
        "p90_pixels": float(np.percentile(finite, 90)) if len(finite) else None,
    }


def evaluate(sequence, rig):
    directory = sequence / "calibration-pairs"
    if json.loads((directory / "report.json").read_text())["status"] != "ready":
        raise ValueError("Held-out pair extraction is incomplete")
    model = pycolmap.Reconstruction(sequence / rig / "model")
    frozen = next(iter(model.frames.values()))
    images = {
        im.name.split("/")[0]: im
        for im in model.images.values()
        if im.frame_id == frozen.frame_id
    }
    buckets = defaultdict(list)
    for path in sorted(directory.glob("*.npz")):
        stamp, first, second = path.stem.split("-")
        group = "within_pilot" if 9 < float(stamp) < 21 else "outside_pilot"
        pair = first + " / " + second
        a, b = images[first], images[second]
        pose = b.cam_from_world() * a.cam_from_world().inverse()
        with np.load(path) as data:
            errors = epipolar_errors(a.camera, b.camera, pose, data["xy0"], data["xy1"])
        for bucket in [("all", "all"), ("all", pair), (group, "all"), (group, pair)]:
            buckets[bucket].append(errors)
    report = {}
    for (group, pair), errors in buckets.items():
        report.setdefault(group, {})[pair] = summary(errors)
    links = [score for pair, score in report["all"].items() if pair != "all"]
    report["status"] = (
        "passes_all_links"
        if all(
            s["matches"] >= 200 and s["fraction_within_3_pixels"] >= 0.8 for s in links
        )
        and len(links) == 6
        else "rejected_all_links"
    )
    report["scope"] = (
        "All LightGlue matches on six adjacent camera pairs in every unused half-second image. Static masks and detector confidence only. No RANSAC, calibration-based rejection, or adjustment on verification frames. Assumes simultaneous exposures. Pair residual measures consistency perpendicular to the viewing rays and cannot verify absolute depth or baseline length."
    )
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--rig", default="rig-opencv")
    args = parser.parse_args()
    if Path(args.rig).name != args.rig or args.rig in (".", ".."):
        raise ValueError("Expected a rig directory name")
    report = evaluate(args.sequence, args.rig)
    (args.sequence / (args.rig + "-independent-epipolar.json")).write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(json.dumps(report["all"], indent=2))


if __name__ == "__main__":
    main()
