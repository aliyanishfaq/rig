"""Composite sky observations from training cameras behind the already-rendered static Gaussian field."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import pycolmap
from PIL import Image

if __package__:
    from .input_geometry import interior_sky, rectification
else:
    from input_geometry import interior_sky, rectification


WIDTH, HEIGHT = 720, 180  # Upper hemisphere; 0.5 degree angular bins.
MIN_ELEVATION_DEGREES = 3
MAX_REFERENCE_METERS = 12.0
MIN_SUPPORTING_TIMES = 3
NEAREST_TIMES = 5
NEUTRAL = np.array([0.13, 0.15, 0.18], dtype=np.float32)


def hemisphere():
    y, x = np.indices((HEIGHT, WIDTH), dtype=np.float32)
    azimuth = (x + 0.5) * (2 * np.pi / WIDTH) - np.pi
    elevation = (y + 0.5) * (np.pi / 2 / HEIGHT)
    return np.stack(
        [
            np.cos(elevation) * np.cos(azimuth),
            np.cos(elevation) * np.sin(azimuth),
            np.sin(elevation),
        ],
        axis=-1,
    )


def read_views(sequence, bundle):
    manifest = json.loads((bundle / "cameras.json").read_text())
    rows = [v for v in manifest["views"] if v["split"] == "train"]
    model = pycolmap.Reconstruction(sequence / "rig-opencv/model")
    registered = {image.name: image for image in model.images.values()}
    calibration = {}
    for row in rows:
        name = f"{row['camera']}/{row['sample']:06d}.jpg"
        image = registered[name]
        key = image.camera_id, row["width"], row["height"]
        if key not in calibration:
            calibration[key] = rectification(
                model.cameras[image.camera_id], row["width"], row["height"]
            )
        K, native, valid = calibration[key]
        if not np.allclose(K, row["K"]):
            raise ValueError(f"Calibration disagrees for sky color sample {row['id']}")
        labels = np.asarray(
            Image.open(sequence / "world-semantics/labels" / (name + ".png"))
        )
        label = cv2.remap(
            labels,
            native,
            None,
            cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=255,
        )
        sky = interior_sky(label, valid)
        rgb = np.asarray(Image.open(bundle / row["image"]).convert("RGB"))
        yield row, rgb, sky, valid & (label != 255)


def build_evidence(sequence, bundle):
    rays = hemisphere()
    groups = {}
    used = []
    for row, rgb, sky, valid in read_views(sequence, bundle):
        used.append(row["id"])
        group = groups.setdefault(row["sample"], {})
        if not group:
            group["rgb"] = np.zeros((HEIGHT, WIDTH, 3), np.float32)
            group["sky"] = np.zeros((HEIGHT, WIDTH), np.uint8)
            group["other"] = np.zeros((HEIGHT, WIDTH), np.uint8)
        pose = np.asarray(row["c2w"], dtype=np.float32)
        if row["camera"] == "front":
            group["position"] = pose[:3, 3].copy()
        camera = rays @ pose[:3, :3]
        K = np.asarray(row["K"])
        projected = camera[..., :2] / np.maximum(camera[..., 2:], 1e-5)
        coords = (projected * [K[0, 0], K[1, 1]] + K[:2, 2] - 0.5).astype(np.float32)
        seen = (camera[..., 2] > 0.1) & (
            cv2.remap(valid.astype(np.uint8), coords, None, cv2.INTER_NEAREST) > 0
        )
        measured = seen & (cv2.remap(sky, coords, None, cv2.INTER_NEAREST) > 0)
        group["other"] += seen & ~measured
        group["sky"] += measured
        colors = cv2.remap(rgb, coords, None, cv2.INTER_LINEAR)
        group["rgb"] += colors.astype(np.float32) * measured[..., None]
    samples = sorted(groups)
    observations = {}
    for key in ("position", "sky", "other", "rgb"):
        observations[key] = np.stack([groups[i][key] for i in samples])
    return observations, used


def local_atlas(evidence, position):
    distances = np.linalg.norm(evidence["position"] - position, axis=1)
    order = np.argsort(distances)[:NEAREST_TIMES]
    order = order[distances[order] <= MAX_REFERENCE_METERS]
    counts = evidence["sky"][order]
    # One non-sky observation close to the novel camera vetoes the ray. Require sky at distinct times.
    supported = (counts > 0).sum(axis=0) >= MIN_SUPPORTING_TIMES
    supported &= evidence["other"][order].sum(axis=0) == 0
    supported[: round(MIN_ELEVATION_DEGREES * HEIGHT / 90), :] = False
    weights = 1 / (2.0 + distances[order])
    denominator = np.sum(counts * weights[:, None, None], axis=0)
    weighted = np.sum(evidence["rgb"][order] * weights[:, None, None, None], axis=0)
    colors = (weighted / np.maximum(denominator[..., None], 1e-7) / 255).astype(
        np.float32
    )
    # Smooth the transition entirely inside the observed region. Wrap longitude at the seam.
    pad = 8
    wrapped = np.pad(supported.astype(np.uint8), ((0, 0), (pad, pad)), mode="wrap")
    margin = cv2.distanceTransform(wrapped, cv2.DIST_L2, 3)[:, pad:-pad]
    confidence = ((margin - 1.5) / 3).clip(0, 1)
    return colors, confidence, len(order)


def composite_pose(evidence, pose, raw, alpha):
    matrix = np.asarray(pose["c2w"], dtype=np.float32)
    atlas, support, nearby = local_atlas(evidence, matrix[:3, 3])
    height, width = alpha.shape
    if (width, height) != (pose["width"], pose["height"]) or raw.shape != (
        height,
        width,
        3,
    ):
        raise ValueError(f"RGB/alpha or camera dimensions differ for {pose['id']}")
    y, x = np.indices((height, width), dtype=np.float32)
    K = np.asarray(pose["K"], dtype=np.float32)
    rays = np.stack(
        [(x + 0.5 - K[0, 2]) / K[0, 0], (y + 0.5 - K[1, 2]) / K[1, 1], np.ones_like(x)],
        axis=-1,
    )
    world = rays @ matrix[:3, :3].T
    azimuth = np.arctan2(world[..., 1], world[..., 0])
    elevation = np.arctan2(world[..., 2], np.hypot(world[..., 0], world[..., 1]))
    coords = np.stack(
        [
            (azimuth + np.pi) * WIDTH / (2 * np.pi) - 0.5,
            elevation * HEIGHT / (np.pi / 2) - 0.5,
        ],
        axis=-1,
    )
    color = cv2.remap(atlas, coords, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    weight = cv2.remap(
        support, coords, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP
    )
    weight[elevation < np.radians(MIN_ELEVATION_DEGREES)] = 0
    transmission = (1 - alpha.astype(np.float32) / 255) * weight
    # Raw is already premultiplied over the known neutral background. Replace only that background's contribution.
    result = raw.astype(np.float32) + 255 * transmission[..., None] * (color - NEUTRAL)
    stats = {
        "nearby_training_instants": nearby,
        "supported_sky_fraction": float((weight > 0).mean()),
        "visible_sky_fraction": float((transmission > 0.5).mean()),
    }
    return np.rint(result).clip(0, 255).astype(np.uint8), stats


def export_sky(sequence, bundle, results):
    output = results / "observed-sky"
    if output.exists():
        raise FileExistsError(output)
    evidence, used = build_evidence(sequence, bundle)
    orbit = results / "orbit"
    poses = json.loads((orbit / "cameras.json").read_text())
    stress = json.loads((orbit / "stress-camera.json").read_text())
    specs = [(f"{i:03d}", pose) for i, pose in enumerate(poses)] + [("stress", stress)]
    report = {
        "source": "Rectified, segmented sky pixels from local training images only",
        "views": used,
        "min_elevation_deg": MIN_ELEVATION_DEGREES,
        "max_camera_distance_m": MAX_REFERENCE_METERS,
        "min_distinct_training_times": MIN_SUPPORTING_TIMES,
        "frames": {},
    }
    with TemporaryDirectory(dir=results) as temporary:
        stage = Path(temporary) / "observed-sky"
        stage.mkdir()
        for name, pose in specs:
            source = orbit / (name + ".png")
            if not source.exists():
                source = orbit / (name + ".jpg")
            raw = np.array(Image.open(source).convert("RGB"))
            alpha = np.array(
                Image.open(results / "orbit-alpha" / (name + ".png")).convert("L")
            )
            image, stats = composite_pose(evidence, pose, raw, alpha)
            report["frames"][name] = stats
            photo = Image.fromarray(image)
            if name in (
                "000",
                f"{len(poses) // 2:03d}",
                f"{len(poses) - 1:03d}",
                "stress",
            ):
                photo.save(stage / (name + ".png"))
            if name != "stress":
                photo.save(stage / (name + ".jpg"), quality=94)
        (stage / "support.json").write_text(json.dumps(report, indent=2) + "\n")
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-framerate",
                    "18",
                    "-i",
                    str(stage / "%03d.jpg"),
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(stage / "orbit.mp4"),
                ],
                check=True,
            )
        stage.rename(output)
    return output


def export_training_masks(sequence, bundle, output):
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        stage = Path(temporary) / "masks"
        stage.mkdir()
        for row, _, sky, valid in read_views(sequence, bundle):
            if row["split"] != "train" or not np.all(valid[sky > 0]):
                raise ValueError(f"Invalid sky labels for {row['id']}")
            Image.fromarray(sky * 255).save(stage / (row["id"] + ".png"))
        stage.rename(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sequence", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--results", type=Path, help="Composite the saved orbit over measured sky"
    )
    target.add_argument(
        "--training-masks-out", type=Path, help="Export training-only binary sky masks"
    )
    args = parser.parse_args()
    if args.results:
        print(export_sky(args.sequence, args.bundle, args.results))
    else:
        print(
            export_training_masks(args.sequence, args.bundle, args.training_masks_out)
        )
