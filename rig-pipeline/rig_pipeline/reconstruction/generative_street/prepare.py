"""Prepare training-only posed surround photographs for generative street models.

The optional panorama projects directions, not scene geometry. It ignores the
six distinct optical centers and leaves unobserved directions explicitly masked.
"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil

import cv2
import numpy as np
from PIL import Image, ImageDraw

CAMERAS = ("front", "left_pillar", "left_repeater", "back", "right_repeater", "right_pillar")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_pose(K, c2w):
    K, c2w = np.asarray(K, dtype=float), np.asarray(c2w, dtype=float)
    if K.shape != (3, 3) or c2w.shape != (4, 4):
        raise ValueError("Expected 3x3 intrinsics and 4x4 camera-to-world pose")
    if not np.isfinite(K).all() or not np.isfinite(c2w).all():
        raise ValueError("Nonfinite camera parameters")
    if not np.allclose(c2w[3], [0, 0, 0, 1]):
        raise ValueError("Invalid homogeneous camera pose")
    R = c2w[:3, :3]
    if not np.allclose(R.T @ R, np.eye(3), atol=1e-5) or not np.isclose(np.linalg.det(R), 1, atol=1e-5):
        raise ValueError("Camera rotation must be proper orthonormal")
    if K[0, 0] <= 0 or K[1, 1] <= 0:
        raise ValueError("Positive focal lengths required")
    return K, c2w


def panorama_directions(width, height):
    # Center faces +X, positive azimuth rotates toward +Y (left); north is up.
    azimuth = np.pi - (np.arange(width) + .5) / width * 2 * np.pi
    elevation = np.pi / 2 - (np.arange(height) + .5) / height * np.pi
    a, e = np.meshgrid(azimuth, elevation)
    return np.stack((np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)), -1)


def project_directions(directions, K, c2w):
    K, c2w = validate_pose(K, c2w)
    rays = np.einsum("...i,ij->...j", directions, c2w[:3, :3])
    projected = np.einsum("...i,ji->...j", rays, K)
    denom = np.maximum(rays[..., 2], 1e-12)
    # Rig calibration uses pixel-center coordinates at half-integers; OpenCV
    # remap uses integer array indices, hence subtract one half here.
    u = projected[..., 0] / denom - .5
    v = projected[..., 1] / denom - .5
    return u.astype(np.float32), v.astype(np.float32), rays[..., 2]


def make_panorama(source, views, output, width=2048):
    height = width // 2
    directions = panorama_directions(width, height)
    accum = np.zeros((height, width, 3), np.float64)
    total = np.zeros((height, width), np.float64)
    for view in views:
        rgb = cv2.imread(str(source / view["image"]), cv2.IMREAD_COLOR)
        valid = cv2.imread(str(source / view["valid"]), cv2.IMREAD_GRAYSCALE)
        u, v, forward = project_directions(directions, view["K"], view["c2w"])
        image = cv2.remap(rgb, u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        coverage = cv2.remap(valid, u, v, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT) > 127
        height_in, width_in = valid.shape
        edge = np.minimum.reduce([u + .5, v + .5, width_in - .5 - u, height_in - .5 - v])
        weight = np.clip(edge / 24, 0, 1) * np.maximum(forward, 0) ** 4 * coverage
        accum += image * weight[..., None]
        total += weight
    covered = total > 1e-6
    pano = np.zeros_like(accum, dtype=np.uint8)
    pano[covered] = np.clip(accum[covered] / total[covered, None], 0, 255).astype(np.uint8)
    cv2.imwrite(str(output / "panorama.png"), pano)
    cv2.imwrite(str(output / "panorama-valid.png"), covered.astype(np.uint8) * 255)
    return {"width": width, "height": height, "covered_pixel_fraction": float(covered.mean()),
            "method": "Rotation-only equirectangular direction projection, feathered camera overlaps",
            "limitations": "Ignores optical-center translations and parallax; black pixels outside panorama-valid.png are unobserved, not observed black surfaces. Not a completed panorama or geometric reconstruction.",
            "convention": "Center +X; image-left toward +Y; top +Z"}


def prepare(source, output, sample=18, multi_samples=(18, 20, 24), panorama_width=2048):
    source, output = source.resolve(), output.resolve()
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    spec = json.loads((source / "cameras.json").read_text())
    provenance_path = source.parent / "provenance.json"
    provenance = json.loads(provenance_path.read_text())
    evidence = {v["id"]: v for v in provenance["samples"]}
    samples = sorted(set([sample, *multi_samples]))
    by_sample = {}
    for tick in samples:
        selected = [v for v in spec["views"] if v["sample"] == tick]
        if len(selected) != 6 or {v["camera"] for v in selected} != set(CAMERAS):
            raise ValueError(f"Sample {tick} must have exactly six camera roles")
        if any(v["split"] != "train" for v in selected):
            raise ValueError(f"Refusing held-out sample {tick}")
        by_sample[tick] = sorted(selected, key=lambda v: CAMERAS.index(v["camera"]))
    output.mkdir(parents=True)
    records = []
    for name, chosen in (("single", [sample]), ("multitime", sorted(set(multi_samples)))):
        root = output / name
        for folder in ("images", "valid", "static_masks"):
            (root / folder).mkdir(parents=True)
        cameras = {}
        prior = {"num_cameras": len(chosen) * 6, "extrinsics": [], "intrinsics": []}
        for tick in chosen:
            for view in by_sample[tick]:
                identifier = view["id"]
                K, c2w = validate_pose(view["K"], view["c2w"])
                cameras[identifier] = {"extrinsic": np.linalg.inv(c2w).tolist(), "intrinsic": K.tolist()}
                prior["extrinsics"].append({"camera_id": identifier, "matrix": c2w.tolist()})
                prior["intrinsics"].append({"camera_id": identifier, "matrix": K.tolist()})
                copies = {}
                for key, folder in (("image", "images"), ("valid", "valid"), ("mask", "static_masks")):
                    path = source / view[key]
                    destination = root / folder / (identifier + ".png")
                    shutil.copyfile(path, destination)
                    copies[key] = {"path": str(destination.relative_to(output)), "sha256": sha256(destination)}
                forward = c2w[:3, 2]
                records.append({"bank": name, "id": identifier, "camera": view["camera"],
                    "sample": tick, "split": "train", "sequence_seconds": view["time_seconds"],
                    "source_mp4_pts_seconds": evidence[identifier]["source_mp4_pts_seconds"],
                    "source_frame_sha256": evidence[identifier]["source_sha256"],
                    "width": view["width"], "height": view["height"], "K": K.tolist(),
                    "c2w": c2w.tolist(), "azimuth_degrees": float(np.degrees(np.arctan2(forward[1], forward[0]))),
                    "elevation_degrees": float(np.degrees(np.arcsin(forward[2]))), **copies})
        (root / "cameras.json").write_text(json.dumps(cameras, indent=2) + "\n")
        (root / "camera_prior.json").write_text(json.dumps(prior, indent=2) + "\n")
    single = by_sample[sample]
    sheet = Image.new("RGB", (3 * 416, 2 * 300), (19, 23, 28))
    draw = ImageDraw.Draw(sheet)
    for i, view in enumerate(single):
        image = Image.open(source / view["image"]).convert("RGB"); image.thumbnail((416, 272))
        x, y = (i % 3) * 416, (i // 3) * 300
        sheet.paste(image, (x, y + 28))
        draw.text((x + 8, y + 7), f"{view['camera']}  /  t={view['time_seconds']:g}s  /  sample {sample}", fill="white")
    sheet.save(output / "six-camera-contact.jpg", quality=95)
    panorama = make_panorama(source, single, output, panorama_width)
    manifest = {"schema_version": 1, "event": provenance["event"], "segment": provenance["segment"],
        "single_sample": sample, "multitime_samples": sorted(set(multi_samples)),
        "source_bundle": str(source), "source_camera_manifest_sha256": sha256(source / "cameras.json"),
        "source_provenance_sha256": sha256(provenance_path), "world": spec["world"],
        "pose_note": "Exact copied estimates from existing bundle; poses associated with sequence sample time, actual source MP4 presentation times retained separately. Calibration is approximate.",
        "selection": "Selected from training-only front-camera contact sheet; sample 18 shows intersection before nearby crossing traffic. No held-out images used.",
        "panorama": panorama, "views": records}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"output": str(output), "single_views": 6, "multitime_views": len(multi_samples)*6, "panorama": panorama}, indent=2))


def self_test():
    # Verify the half-pixel convention and rotation direction against exact rays.
    K = np.array([[500., 0, 320], [0, 510, 208], [0, 0, 1]])
    pose = np.eye(4)
    pose[:3, :3] = [[0, 0, 1], [-1, 0, 0], [0, -1, 0]]
    pixels = np.array([[.5, .5, 1], [319.5, 207.5, 1], [639.5, 415.5, 1]])
    rays = pixels @ np.linalg.inv(K).T @ pose[:3, :3].T
    rays /= np.linalg.norm(rays, axis=1, keepdims=True)
    u, v, forward = project_directions(rays, K, pose)
    np.testing.assert_allclose(u, pixels[:, 0] - .5, atol=1e-4)
    np.testing.assert_allclose(v, pixels[:, 1] - .5, atol=1e-4)
    assert (forward > 0).all()
    pose[:3, 3] = [3, -2, 1]
    np.testing.assert_allclose(project_directions(rays, K, pose)[0], u)
    np.testing.assert_allclose(np.linalg.norm(panorama_directions(64, 32), axis=-1), 1)
    np.testing.assert_allclose(np.linalg.inv(pose) @ pose, np.eye(4))
    bad = pose.copy(); bad[0, 0] = 2
    try:
        validate_pose(K, bad)
    except ValueError:
        pass
    else:
        raise AssertionError("Improper pose accepted")
    print("Passed ray projection, half-pixel, direction norm, translation invariance, pose inversion and invalid-pose checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?")
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--sample", type=int, default=18)
    parser.add_argument("--multi-samples", type=int, nargs="+", default=[18, 20, 24])
    parser.add_argument("--panorama-width", type=int, default=2048)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.source is None or args.output is None:
        parser.error("source and output are required")
    else:
        prepare(args.source, args.output, args.sample, args.multi_samples, args.panorama_width)
