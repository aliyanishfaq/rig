"""Texture the measured road and depth-supported static surfaces from the recording."""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from depth_alignment import evaluate_depth
from road_texture import road_patch
from traffic.scene import Scene, fit_road


def scene_patch(scene, frame, camera, time, fit, destination):
    name = f"{camera}/{frame['sample_id']:06d}.jpg"
    labels = Image.open(scene.sequence / "world-semantics/labels" / (name + ".png"))
    width, height = frame["width"], frame["height"]
    labels = np.array(labels.resize((width, height), Image.Resampling.NEAREST))
    relative = np.fromfile(
        scene.sequence / "depth-preview" / frame["depth"], dtype="<f4"
    ).reshape(height, width)
    depth = evaluate_depth(relative, fit)
    valid = (
        np.isfinite(depth)
        & (depth > fit["minimum_depth"])
        & (depth < fit["maximum_depth"])
        & (labels > 0)
        & (labels < 10)
    )
    valid = cv2.erode(valid.astype("uint8"), np.ones((3, 3), "uint8"))
    iy, ix = np.mgrid[
        3 : int(height * 0.85) : 3, int(width * 0.05) : int(width * 0.95) : 3
    ]
    z = depth[iy, ix].ravel()
    classes = labels[iy, ix].ravel()
    a = np.arange(iy.size).reshape(iy.shape)[:-1, :-1]
    quads = np.stack((a, a + 1, a + ix.shape[1] + 1, a + ix.shape[1]), axis=-1).reshape(
        -1, 4
    )
    quads = quads[valid[iy, ix].ravel()[quads].all(axis=1)]
    quads = quads[
        (np.ptp(classes[quads], axis=1) == 0)
        & (np.max(z[quads], axis=1) < 1.12 * np.min(z[quads], axis=1))
    ]
    if not len(quads):
        return
    vertices, indices = np.unique(quads[:, [0, 1, 2, 0, 2, 3]], return_inverse=True)
    uv = np.column_stack(
        ((ix.ravel()[vertices] + 0.5) / width, (iy.ravel()[vertices] + 0.5) / height)
    )
    lens, rotation, center = scene.camera_pose(camera, time)
    rays = lens.cam_from_img(uv * [lens.width, lens.height])
    camera_xyz = np.column_stack((rays, np.ones(len(rays)))) * z[vertices, None]
    xyz = np.einsum("ij,kj->ik", camera_xyz, rotation) * 10 + center
    uv[:, 1] = 1 - uv[:, 1]
    prefix = name.replace("/", "-").removesuffix(".jpg")
    np.column_stack((xyz, uv)).astype("<f4").tofile(
        destination / (prefix + "-vertices.bin")
    )
    indices.ravel().astype("<u4").tofile(destination / (prefix + "-indices.bin"))
    image = Image.open(scene.sequence / "images" / name)
    image.thumbnail((1024, 1024))
    image.save(destination / (prefix + ".jpg"), quality=90)
    return {
        "vertices": prefix + "-vertices.bin",
        "indices": prefix + "-indices.bin",
        "texture": prefix + ".jpg",
        "triangles": indices.size // 3,
        "source": name,
        "depth_anchor_error": fit["median_withheld_relative_depth_error"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model = "rig-opencv"
    scene = Scene(args.sequence, args.sequence / model / "model")
    world = json.loads((args.sequence / "world-preview/manifest.json").read_text())
    depths = json.loads((args.sequence / "depth-preview/manifest.json").read_text())
    _, _, _, road = fit_road(scene.road_landmarks(), scene.poses["front"][-1])
    args.output.mkdir(parents=True, exist_ok=False)
    patches = [road_patch(scene, road, args.output)]
    # Nearby keyframes supply areas hidden from the center of the intersection.
    for frame in world["frames"][::3]:
        for camera, fit in frame["depth_fits"].items():
            if fit["median_withheld_relative_depth_error"] > 0.23:
                continue
            entry = next(
                f
                for f in depths["cameras"][camera]["frames"]
                if f["sample_id"] == frame["sample_id"]
            )
            patch = scene_patch(
                scene, entry, camera, frame["time_seconds"], fit, args.output
            )
            if patch:
                patches.append(patch)
    report = {
        "calibration": model,
        "patches": patches,
        "triangles": sum(p["triangles"] for p in patches),
    }
    (args.output / "manifest.json").write_text(
        json.dumps(report, indent=2, allow_nan=False)
    )
    print(len(patches), "patches;", report["triangles"], "triangles")


if __name__ == "__main__":
    main()
