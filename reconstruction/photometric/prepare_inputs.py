"""Prepare a private, calibrated, six-camera train/evaluation split from a Rig sequence."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import pycolmap
from input_depth import add_supported_points, depths_for_training
from input_geometry import (
    CAMERAS,
    InputView,
    interior_sky,
    metric_pose,
    rectification,
    triangulate_training_tracks,
    world_transforms,
)
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from traffic.scene import fit_road


def write_mask(path, mask):
    if not cv2.imwrite(str(path), mask.astype("uint8") * 255):
        raise OSError(path)


def apply_transform(xyz, matrix):
    with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
        transformed = np.asarray(xyz) @ matrix[:3, :3].T + matrix[:3, 3]
    if not np.isfinite(transformed).all():
        raise ValueError("Nonfinite transformed points")
    return transformed


def train_road(train, anchors, display_matrix):
    # Fit in the legacy Rig Y-up convention, using only the retriangulated training points.
    inverse = np.linalg.inv(display_matrix)
    votes = Counter()
    total = Counter()
    for i, observations in anchors.items():
        for uv, xyz in observations:
            key = tuple(xyz)
            x, y = np.floor(uv).astype(int)
            total[key] += 1
            votes[key] += int(train[i].labels[y, x] == 0)
    accepted = np.array(
        [k for k, n in votes.items() if n >= 2 and n >= 0.75 * total[k]]
    )
    front_centers = [v.pose[:3, 3] for v in train if v.info["camera"] == "front"]
    _, _, _, plane = fit_road(
        apply_transform(accepted, inverse), apply_transform(front_centers, inverse)
    )
    return plane


def save_view(
    sequence, folder, image, lens, native, intrinsic, valid, pose, clock, held
):
    cam, filename = image.name.split("/")
    sample = int(Path(filename).stem)
    name = f"{sample:06d}-{cam}"
    entry = clock[cam][sample]
    original = sequence / entry["image"]
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    if digest != entry["sha256"]:
        raise ValueError(f"Source hash mismatch {name}")
    rgb = cv2.cvtColor(cv2.imread(str(original)), cv2.COLOR_BGR2RGB)
    labels = cv2.imread(
        str(sequence / "world-semantics/labels" / (image.name + ".png")),
        cv2.IMREAD_GRAYSCALE,
    )
    static = cv2.imread(
        str(sequence / "world-semantics" / (image.name + ".png")), cv2.IMREAD_GRAYSCALE
    )
    if (
        rgb.shape[:2] != (lens.height, lens.width)
        or labels.shape != rgb.shape[:2]
        or static.shape != labels.shape
    ):
        raise ValueError(f"Unexpected source dimensions {name}")
    rgb = cv2.remap(rgb, native, None, cv2.INTER_LINEAR)
    labels = cv2.remap(
        labels,
        native,
        None,
        cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=255,
    )
    mask = (
        (cv2.remap(static, native, None, cv2.INTER_NEAREST) > 0) & (labels < 10) & valid
    )
    paths = {
        k: f"{d}/{name}.png"
        for k, d in [("image", "images"), ("mask", "masks"), ("valid", "valid")]
    }
    # Pixel recordings are written without GPS, timestamps, EXIF or other original container metadata.
    Image.fromarray(rgb).save(folder / paths["image"], compress_level=2)
    write_mask(folder / paths["mask"], mask)
    write_mask(folder / paths["valid"], valid)
    h, w = valid.shape
    info = {
        "id": name,
        "camera": cam,
        "sample": sample,
        "split": "holdout" if held else "train",
        "width": w,
        "height": h,
        "time_seconds": entry["time_seconds"],
        "K": intrinsic.tolist(),
        "c2w": pose.tolist(),
        **{k: None if held else v for k, v in paths.items()},
    }
    provenance = {
        "id": name,
        "source_sha256": digest,
        "source_mp4_pts_seconds": entry["source_pts_seconds"],
        "sequence_seconds": entry["time_seconds"],
        "split": info["split"],
        "static_fraction": float(mask.mean()),
        "valid_fraction": float(valid.mean()),
    }
    return InputView(
        info, image, lens, rgb, mask, labels, valid, native, intrinsic, pose
    ), provenance


def prepare(sequence, destination, held_samples, width, height):
    training = destination / "training-input"
    holdout = destination / "holdout"
    sky_masks = destination / "training-sky"
    for folder in (training, holdout):
        for sub in ("images", "masks", "valid"):
            (folder / sub).mkdir(parents=True, exist_ok=False)
    sky_masks.mkdir()
    source = json.loads((sequence / "sequence.json").read_text())
    clock = {
        c: {r["sample_id"]: r for r in v["samples"]}
        for c, v in source["cameras"].items()
    }
    model = pycolmap.Reconstruction(sequence / "rig-opencv/model")
    registered = {i.name: i for i in model.images.values()}
    samples = sorted({int(Path(k).stem) for k in registered})
    if (
        len(samples) < 5
        or any(s not in samples[1:-1] for s in held_samples)
        or not held_samples
    ):
        raise ValueError("Holdout samples must be registered interior times")
    ref = registered[f"front/{samples[0]:06d}.jpg"]
    scale = json.loads((sequence / "rig-opencv-telemetry-scale.json").read_text())[
        "meters_per_model_unit"
    ]
    initial, display = world_transforms(
        ref, {"normal": [0.0, 1.0, 0.0], "offset": 0.0}, scale
    )
    tables = {
        i: rectification(lens, width, height) for i, lens in model.cameras.items()
    }
    train, views, provenance = [], [], []
    for sample in samples:
        for camera in CAMERAS:
            im = registered[f"{camera}/{sample:06d}.jpg"]
            K, native, valid = tables[im.camera_id]
            held = sample in held_samples
            v, p = save_view(
                sequence,
                holdout if held else training,
                im,
                model.cameras[im.camera_id],
                native,
                K,
                valid,
                metric_pose(im, initial, scale),
                clock,
                held,
            )
            if not held:
                write_mask(
                    sky_masks / (v.info["id"] + ".png"), interior_sky(v.labels, v.valid)
                )
                train.append(v)
            views.append(v.info)
            provenance.append(p)
    print(
        f"Exported {len(train)} train and {len(views) - len(train)} local held-out views",
        flush=True,
    )
    sparse, rgb, anchors, errors = triangulate_training_tracks(train)
    plane = train_road(train, anchors, display)
    final, from_display = world_transforms(ref, plane, scale)
    final_from_initial = final @ np.linalg.inv(initial)
    sparse = apply_transform(sparse, final_from_initial)
    for i in anchors:
        anchors[i] = [
            (uv, apply_transform(x, final_from_initial)) for uv, x in anchors[i]
        ]
    by_id = {v.info["id"]: v for v in train}
    for row in views:
        im = registered[f"{row['camera']}/{row['sample']:06d}.jpg"]
        pose = metric_pose(im, final, scale)
        row["c2w"] = pose.tolist()
        if row["id"] in by_id:
            by_id[row["id"]].pose = pose
    depth_meta = json.loads((sequence / "depth-preview/manifest.json").read_text())
    depths, fits = depths_for_training(sequence, train, anchors, depth_meta)
    dense, dense_rgb, road = add_supported_points(train, depths)
    xyz = np.concatenate([sparse, dense]).astype("<f4")
    colors = np.concatenate([rgb, dense_rgb]).astype("uint8")
    kind = np.r_[np.zeros(len(sparse)), np.where(road, 1, 2)].astype("uint8")
    np.savez_compressed(training / "seed.npz", xyz=xyz, rgb=colors, kind=kind)
    ego = []
    for row in views:
        if row["camera"] == "front":
            T = np.asarray(row["c2w"])
            center = T[:3, 3].copy()
            center[2] = 0.0
            ego.append(
                {
                    "sample": row["sample"],
                    "time_seconds": row["time_seconds"],
                    "position": center.tolist(),
                    "heading_radians": float(np.arctan2(T[1, 2], T[0, 2])),
                }
            )
    world = {
        "axes": "x forward, y left, z up; road plane z=0; metres from estimated wheel-speed scale",
        "camera_axes": "OpenCV x right, y down, z forward; pixels centered at half-integers",
        "from_legacy_display": from_display.tolist(),
        "origin": "Road below the first registered front camera",
        "ego_reference": "Projection of front camera center onto fitted road; wheel axle location unavailable",
    }
    data = {
        "schema_version": 1,
        "cameras": list(CAMERAS),
        "world": world,
        "views": views,
        "ego": ego,
        "seed": "seed.npz",
        "seed_counts": {
            "tracks": len(sparse),
            "road": int(road.sum()),
            "depth": int((~road).sum()),
        },
    }
    (training / "cameras.json").write_text(json.dumps(data, indent=2) + "\n")
    provenance = {
        "segment": source["segment_id"],
        "event": source["event_id"],
        "samples": provenance,
        "image_split": "Every camera at each requested holdout instant omitted from photometric fit, seed colors and dense/sparse triangulation. Original rig solve and COLMAP correspondences used this window including target images. This measures conditional heldout rendering, not independent camera calibration.",
        "pose_estimate": "rig-opencv, original fixed full-window fit",
        "metric_scale": scale,
        "train_road": plane,
        "depth_model": depth_meta["model"],
        "depth_revision": depth_meta["model_revision"],
        "depth_fits": fits,
        "seed_counts": data["seed_counts"],
        "train_track_reprojection_pixels": {
            "median": float(np.median(errors)),
            "p90": float(np.quantile(errors, 0.9)),
        },
    }
    (destination / "provenance.json").write_text(
        json.dumps(provenance, indent=2) + "\n"
    )
    print(
        data["seed_counts"], provenance["train_track_reprojection_pixels"], flush=True
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequence", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--hold-samples", type=int, nargs="+", required=True)
    parser.add_argument("--width", type=int, default=832)
    parser.add_argument("--height", type=int, default=544)
    args = parser.parse_args()
    prepare(
        args.sequence, args.destination, set(args.hold_samples), args.width, args.height
    )
