"""Fit a pillar pose on one labeled turn, then test a separate turn and original holdout."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import numpy as np
import pycolmap
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation
from calibration_turn_tracks import evaluate_component
from calibration_validation import reserve_observations


def tracked_corners(sequence, base, scale, target):
    directory = sequence / "front-turn-transfer"
    metadata = json.loads((sequence / "sequence.json").read_text())
    corners = defaultdict(list)
    for component in sorted((directory / "front-odometry").iterdir()):
        evaluate_component(
            pycolmap.Reconstruction(component),
            metadata,
            base,
            scale,
            directory / "learned-pairs",
            corners,
        )
    return np.array(corners[target])


def residuals(delta, frozen, camera, xyz, observed, scale, scoring=False):
    rotation = Rotation.from_rotvec(delta[:3]).as_matrix() @ frozen.rotation.matrix()
    in_camera = xyz @ rotation.T + frozen.translation * scale + delta[3:]
    raw = camera.img_from_cam(in_camera) - observed
    valid = (in_camera[:, 2] > 0) & np.all(np.isfinite(raw), axis=1)
    # Preserve failures in all scores. Invalid projections contribute capped, fixed
    # penalty in this robust local fit; they supply no local geometric gradient.
    if scoring:
        return np.where(valid[:, None], raw, np.inf)
    return np.where(valid[:, None], np.clip(raw, -1e5, 1e5), 1e5)


def statistics(errors):
    valid = np.isfinite(errors)
    return {
        "observations": len(errors),
        "within_3_pixels": int(np.sum(errors <= 3)),
        "fraction_within_3_pixels": float(np.mean(errors <= 3)),
        "median_pixels": float(np.median(errors[valid])) if valid.any() else None,
        "p90_pixels": float(np.percentile(errors[valid], 90)) if valid.any() else None,
    }


def original_check(model, held, name, frozen, delta, scale):
    before = []
    after = []
    for pid, iid, pixel in held:
        initial = updated = np.inf
        if pid in model.points3D:
            im = model.images[iid]
            xyz = model.points3D[pid].xyz
            p = im.project_point(xyz)
            if p is not None:
                initial = updated = np.linalg.norm(p - pixel)
            if im.name.startswith(name + "/"):
                point = (im.frame.rig_from_world * xyz) * scale
                updated = np.linalg.norm(
                    residuals(
                        delta,
                        frozen,
                        im.camera,
                        point[None, :],
                        pixel[None, :],
                        scale,
                        scoring=True,
                    )
                )
        before.append(initial)
        after.append(updated)
    return {
        "before": statistics(np.array(before)),
        "after": statistics(np.array(after)),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("training_turn", type=Path)
    parser.add_argument("test_turn", type=Path)
    parser.add_argument(
        "--sensor", choices=["left_pillar", "right_pillar"], default="right_pillar"
    )
    args = parser.parse_args()
    if args.training_turn.resolve() == args.test_turn.resolve():
        raise ValueError("Testing must use a distinct sequence")
    model = pycolmap.Reconstruction(args.source / "rig-opencv/model")
    frame = next(iter(model.frames))
    base = {
        im.name.split("/")[0]: im
        for im in model.images.values()
        if im.frame_id == frame
    }
    scale = json.loads((args.source / "rig-opencv-telemetry-scale.json").read_text())[
        "meters_per_model_unit"
    ]
    frozen = (
        base[args.sensor].cam_from_world() * base["front"].cam_from_world().inverse()
    )
    camera = base[args.sensor].camera
    rows = tracked_corners(args.training_turn, base, scale, args.sensor)
    if len(rows) < 200:
        raise ValueError(
            "Need at least 200 independently triangulated training corners"
        )

    def residual(vector, measurements, scoring=False):
        return residuals(
            vector,
            frozen,
            camera,
            measurements[:, :3],
            measurements[:, 3:5],
            scale,
            scoring,
        )

    # Direct measured mount perturbation only. Reject physically large offsets and
    # estimates that hit a bound in the local fit.
    zero = np.zeros(6)
    limits = np.r_[np.full(3, np.deg2rad(5)), np.full(3, 0.35)]
    fit = least_squares(
        lambda x: residual(x, rows).ravel(),
        zero,
        bounds=(-limits, limits),
        loss="cauchy",
        f_scale=3,
        max_nfev=100,
    )
    test = tracked_corners(args.test_turn, base, scale, args.sensor)

    def score(data):
        return {
            label: statistics(np.linalg.norm(residual(x, data, scoring=True), axis=1))
            for label, x in [("before", zero), ("after", fit.x)]
        }

    held = reserve_observations(
        pycolmap.Reconstruction(args.source / "rig-opencv/cropped")
    )
    report = {
        "sensor": args.sensor,
        "training_segment": args.training_turn.name,
        "test_segment": args.test_turn.name,
        "training": score(rows),
        "independent_turn": score(test),
        "existing_holdout": original_check(
            model, held, args.sensor, frozen, fit.x, scale
        ),
        "rotation_correction_degrees": float(np.rad2deg(np.linalg.norm(fit.x[:3]))),
        "translation_correction_meters": fit.x[3:].tolist(),
        "componentwise_bound_reached": bool(np.any(fit.active_mask)),
        "scope": "All eligible training observations included. Sensor pose adjusted in the front-camera coordinate system. All lens, ego and landmark parameters frozen. Transfer corner coordinates measured in different footage. The existing 4862-check retains the original denominator.",
    }
    accepted = (
        not report["componentwise_bound_reached"]
        and report["independent_turn"]["after"]["observations"] >= 200
        and report["independent_turn"]["after"]["fraction_within_3_pixels"] >= 0.8
        and report["existing_holdout"]["after"]["fraction_within_3_pixels"] >= 0.8
    )
    report["status"] = (
        "passes_transfer_checks" if accepted else "rejected_transfer_checks"
    )
    output = args.training_turn / ("transfer-fit-" + args.sensor + ".json")
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
