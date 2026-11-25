"""Predict later pillar pixels from appearance-consistent triangles in a separate turn."""

import argparse
import json
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np
import pycolmap
from calibration_epipolar import epipolar_errors, summary
from calibration_scale import estimate


def triangulate(first, second):
    pose_a, xy_a, camera_a = first
    pose_b, xy_b, camera_b = second
    ray_a = camera_a.cam_from_img(np.asarray(xy_a, dtype=float))
    ray_b = camera_b.cam_from_img(np.asarray(xy_b, dtype=float))
    if ray_a is None or ray_b is None:
        return None
    p = cv2.triangulatePoints(pose_a.matrix(), pose_b.matrix(), ray_a, ray_b).ravel()
    if abs(p[-1]) < 1e-9:
        return None
    xyz = p[:3] / p[-1]
    rays = []
    for pose, measured, camera in (first, second):
        v = pose * xyz
        predicted = camera.img_from_cam(v)
        if v[2] <= 0 or predicted is None or np.linalg.norm(predicted - measured) > 3:
            return None
        ray = xyz - pose.inverse().translation
        rays.append(ray / np.linalg.norm(ray))
    angle = np.degrees(np.arccos(np.clip(np.dot(*rays), -1.0, 1.0)))
    return (angle, xyz) if angle >= 1 else None


def evaluate_component(model, metadata, base, rig_scale, directory, corners=None):
    images = {int(Path(im.name).stem): im for im in model.images.values()}
    if len(images) < 5:
        return {
            "status": "insufficient_intervals_for_scale",
            "front_poses": len(images),
        }
    scale_result = estimate(metadata, model)
    scale = scale_result["meters_per_model_unit"]
    all_results = {}
    for name in set(metadata["cameras"]) & {"left_pillar", "right_pillar"}:
        frozen = base[name].cam_from_world() * base["front"].cam_from_world().inverse()
        relative = pycolmap.Rigid3d(
            frozen.rotation, frozen.translation * rig_scale / scale
        )
        graph = {}
        for path in directory.glob("*-front-*.npz"):
            left, _, right = path.stem.split("-")
            if int(left) in images and int(right) in images:
                with np.load(path) as data:
                    graph[int(left), int(right)] = set(map(tuple, data["ids"]))
        raw_errors = []
        tested = []
        cycle_count = 0
        target_frames = 0
        for right, ego in images.items():
            candidates = defaultdict(dict)
            pose = relative * ego.cam_from_world()
            for left, image in images.items():
                path = directory / f"{left:06d}-{name}-{right:06d}.npz"
                if not path.exists():
                    continue
                with np.load(path) as data:
                    errors = epipolar_errors(
                        base["front"].camera,
                        base[name].camera,
                        pose * image.cam_from_world().inverse(),
                        data["xy0"],
                        data["xy1"],
                    )
                    raw_errors.append(errors)
                    for ids, x, y in zip(data["ids"], data["xy0"], data["xy1"]):
                        candidates[int(ids[1])][left] = (int(ids[0]), x, y)
            checks = []
            for track in candidates.values():
                projected = []
                cycle = False
                for i, j in combinations(sorted(track), 2):
                    a, px, y = track[i]
                    b, qx, _ = track[j]
                    if (a, b) not in graph.get((i, j), set()):
                        continue
                    cycle = True
                    point = triangulate(
                        (images[i].cam_from_world(), px, base["front"].camera),
                        (images[j].cam_from_world(), qx, base["front"].camera),
                    )
                    if point is not None:
                        projected.append((point[0], point[1], y))
                cycle_count += int(cycle)
                if projected:
                    _, xyz, xy = max(projected, key=lambda item: item[0])
                    if corners is not None:
                        front_meters = (ego.cam_from_world() * xyz) * scale
                        corners[name].append(np.r_[front_meters, xy, right])
                    camera_point = pose * xyz
                    pixel = base[name].camera.img_from_cam(camera_point)
                    checks.append(
                        np.linalg.norm(pixel - xy)
                        if pixel is not None and camera_point[2] > 0
                        else np.inf
                    )
            if checks:
                tested.append(np.asarray(checks))
                target_frames += 1
        all_results[name] = {
            "front_poses": len(images),
            "front_scale_check": scale_result["alternating_interval_check"],
            "matches": summary(raw_errors) if raw_errors else None,
            "closed_appearance_triangles": cycle_count,
            "independently_triangulated": summary(tested) if tested else None,
            "triangulated_target_frames": target_frames,
        }
    return all_results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--learned-odometry", action="store_true")
    args = parser.parse_args()
    directory = args.sequence / (
        "front-turn-learned" if args.learned_odometry else "front-turn-transfer"
    )
    if (
        json.loads((directory / "learned-pairs/report.json").read_text())["status"]
        != "ready"
    ):
        raise ValueError("Match extraction incomplete")
    source = pycolmap.Reconstruction(args.source / "rig-opencv/model")
    frame = next(iter(source.frames))
    base = {
        im.name.split("/")[0]: im
        for im in source.images.values()
        if im.frame_id == frame
    }
    scale = json.loads((args.source / "rig-opencv-telemetry-scale.json").read_text())[
        "meters_per_model_unit"
    ]
    metadata = json.loads((args.sequence / "sequence.json").read_text())
    result = {
        component.name: evaluate_component(
            pycolmap.Reconstruction(component),
            metadata,
            base,
            scale,
            directory / "learned-pairs",
        )
        for component in sorted((directory / "front-odometry").iterdir())
    }
    report = {
        "results": result,
        "missing_cameras": metadata["missing_cameras"],
        "scope": "All native-resolution LightGlue appearance matches at lags of 1-4 s are counted in matches. Triangulation additionally requires two distinct earlier front observations, all three independently matched image pairs, at least one degree of front triangulation angle, and at most three pixels of error in both front training views. Every eligible later pillar observation is scored. Front-only odometry and Tesla speed establish the reference; pillar observations never fit poses or choose among triangulations.",
    }
    (directory / "learned-transfer.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
