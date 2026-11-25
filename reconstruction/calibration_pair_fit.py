"""Check how well each sensor pair generalizes when fitted separately on other times."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pycolmap
from calibration_epipolar import summary
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation


def ray_derivatives(camera, xy):
    rays = np.column_stack((camera.cam_from_img(xy), np.ones(len(xy))))
    delta = 0.1 * np.eye(2)
    derivatives = np.stack(
        [
            (camera.cam_from_img(xy + d) - camera.cam_from_img(xy - d)) / 0.2
            for d in delta
        ],
        axis=1,
    )
    return rays, derivatives


def signed_errors(pose, data):
    rays_a, gradients_a, rays_b, gradients_b = data
    rotation = Rotation.from_rotvec(pose[:3]).as_matrix()
    azimuth, elevation = pose[3:]
    translation = [
        np.cos(elevation) * np.cos(azimuth),
        np.cos(elevation) * np.sin(azimuth),
        np.sin(elevation),
    ]
    rotated = rays_a @ rotation.T
    normals_b = np.cross(translation, rotated)
    normals_a = np.cross(rays_b, translation) @ rotation
    constraint = np.einsum("ni,ni->n", rays_b, normals_b)
    slope_a = np.linalg.norm(
        np.einsum("nki,ni->nk", gradients_a, normals_a[:, :2]), axis=1
    )
    slope_b = np.linalg.norm(
        np.einsum("nki,ni->nk", gradients_b, normals_b[:, :2]), axis=1
    )
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        result = constraint / np.minimum(slope_a, slope_b)
    return np.where(np.isfinite(result), result, 1e5)


def overlap(source, target, pose):
    u, v = np.meshgrid(np.arange(4, source.width, 8), np.arange(4, source.height, 8))
    pixels = np.column_stack((u.ravel(), v.ravel()))
    rays = np.column_stack((source.cam_from_img(pixels), np.ones(len(pixels))))
    rotated = rays @ pose.rotation.matrix().T
    visible = rotated[:, 2] > 0
    uv = target.img_from_cam(rotated[visible])
    inside = np.all((uv > 0) & (uv < [target.width, target.height]), axis=1)
    return float(inside.sum() / len(rays))


def compare(sequence, rig):
    base = pycolmap.Reconstruction(sequence / rig / "model")
    frame = next(iter(base.frames.values()))
    images = {
        im.name.split("/")[0]: im
        for im in base.images.values()
        if im.frame_id == frame.frame_id
    }
    pairs = defaultdict(lambda: [[], []])
    for path in sorted((sequence / "calibration-pairs").glob("*.npz")):
        stamp, a, b = path.stem.split("-")
        with np.load(path) as data:
            left = ray_derivatives(images[a].camera, data["xy0"])
            right = ray_derivatives(images[b].camera, data["xy1"])
            pairs[a, b][int(float(stamp)) % 2].append((*left, *right))
    report = {}
    for (a, b), (train, test) in pairs.items():
        pose = images[b].cam_from_world() * images[a].cam_from_world().inverse()
        tx, ty, tz = pose.translation / np.linalg.norm(pose.translation)
        initial = np.r_[
            Rotation.from_matrix(pose.rotation.matrix()).as_rotvec(),
            np.arctan2(ty, tx),
            np.arcsin(tz),
        ]
        train_data = [np.concatenate(chunk) for chunk in zip(*train)]
        fitted = least_squares(
            signed_errors,
            initial,
            args=(train_data,),
            loss="cauchy",
            f_scale=2,
            max_nfev=80,
        )
        seed_errors = [abs(signed_errors(initial, data)) for data in test]
        after_errors = [abs(signed_errors(fitted.x, data)) for data in test]
        report[a + " / " + b] = {
            "training_matches": len(train_data[0]),
            "before": summary(seed_errors),
            "after": summary(after_errors),
            "source_infinite_ray_overlap_fraction": overlap(
                images[a].camera, images[b].camera, pose
            ),
        }
    return {
        "pairs": report,
        "scope": "Pairwise rotation and translation direction only. Lens parameters held fixed. All matching results on even-indexed half-seconds fitted with Cauchy loss. All odd-indexed half-seconds scored without match filtering. Repeated landmarks can occur. Articulated independent pairs do not define a joint metric rig.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--rig", default="rig-opencv")
    args = parser.parse_args()
    if Path(args.rig).name != args.rig or args.rig in (".", ".."):
        raise ValueError("Expected a rig directory name")
    report = compare(args.sequence, args.rig)
    (args.sequence / (args.rig + "-pair-refits.json")).write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
