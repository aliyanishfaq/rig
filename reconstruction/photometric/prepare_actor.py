"""Collect a tracked actor's observed RGB in canonical object coordinates for Gaussian fitting."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image

# The calibration and trajectory modules live alongside the photometric package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from traffic.scene import Scene
from traffic.turning import yaw_rotation


def rectify_crop(photo, polygon, lens, size):
    native_scale = np.array([lens.width / photo.width, lens.height / photo.height])
    points = np.asarray(polygon, dtype=float)
    rays = lens.cam_from_img((points + 0.5) * native_scale)
    if not np.isfinite(rays).all():
        return None
    low, high = rays.min(axis=0), rays.max(axis=0)
    focal = size * 0.77 / max(high - low)
    principal = size / 2 - focal * (low + high) / 2
    yy, xx = np.indices((size, size))
    query = np.stack(
        [
            (xx + 0.5 - principal[0]) / focal,
            (yy + 0.5 - principal[1]) / focal,
            np.ones_like(xx),
        ],
        -1,
    )
    uv = (
        (lens.img_from_cam(query.reshape(-1, 3)) / native_scale - 0.5)
        .astype("f4")
        .reshape(size, size, 2)
    )
    mask = np.zeros((photo.height, photo.width), dtype=np.uint8)
    cv2.fillPoly(mask, [np.rint(points).astype("i4")], 255)
    alpha = cv2.remap(mask, uv, None, cv2.INTER_LINEAR)
    if (alpha > 127).sum() < 250:
        return None
    pixels = cv2.remap(np.asarray(photo.convert("RGB")), uv, None, cv2.INTER_LINEAR)
    pixels[alpha == 0] = 0
    # A crop can extend beyond a wide-angle source frame. Reserve an invisible RGB
    # sentinel at alpha zero so the fitter can disregard these unobserved rays.
    valid = (
        (uv[..., 0] >= 0)
        & (uv[..., 0] < photo.width - 1)
        & (uv[..., 1] >= 0)
        & (uv[..., 1] < photo.height - 1)
    )
    alpha[~valid] = 0
    pixels[~valid] = (255, 0, 255)
    return Image.fromarray(np.dstack((pixels, alpha))), [
        [focal, 0, principal[0]],
        [0, focal, principal[1]],
        [0, 0, 1],
    ]


def prepare(args):
    manifest = json.loads((args.replay / "tracks/manifest.json").read_text())
    track = next(t for t in manifest["tracks"] if t["id"] == args.actor)
    if track["representation"] != "silhouette visual hull":
        raise ValueError("This fit needs a previously reconstructed vehicle hull")
    profile = json.loads(args.cameras.read_text())["world"]["from_legacy_display"]
    similarity = np.asarray(profile)
    scale = np.linalg.norm(similarity[:3, 0])
    scene = Scene(args.sequence, args.sequence / "rig-opencv/model")
    track_data = json.loads((args.traffic / "tracks.json").read_text())
    poses = {round(pose["t"], 5): pose for pose in track["samples"]}
    accepted = []
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise FileExistsError(args.output)
    with TemporaryDirectory(dir=args.output.parent) as stage:
        out = Path(stage) / "data"
        for split in ["training-input", "holdout"]:
            (out / split / "images").mkdir(parents=True)
        for frame in track_data["frames"]:
            t, frame_id = round(frame["time_seconds"], 5), frame["sample_id"]
            if t not in poses:
                continue
            pose = poses[t]
            body_rotation = yaw_rotation(pose["yaw"])
            body_center = np.asarray(pose["position"])
            # Reserve whole timestamps from both cameras, including a gap on each side.
            split = "holdout" if frame_id % 13 in (1, 2, 3) else "training-input"
            for camera in track["cameras"]:
                view = frame["cameras"][camera]
                detection = next(
                    (
                        item
                        for item in view["instances"]
                        if item["track_id"] in track["source_tracks"]
                    ),
                    None,
                )
                if detection is None:
                    continue
                lens, rotation, eye = scene.camera_pose(camera, t)
                with Image.open(args.traffic / view["image"]) as photo:
                    result = rectify_crop(photo, detection["polygon"], lens, args.size)
                    if result is None:
                        continue
                    crop, K = result
                relative = np.eye(4)
                relative[:3, :3] = body_rotation.T @ rotation
                relative[:3, 3] = scale * (body_rotation.T @ (eye - body_center))
                world_from_actor = np.eye(4)
                world_from_actor[:3, :3] = similarity[:3, :3] @ body_rotation / scale
                world_from_actor[:3, 3] = (
                    similarity[:3, :3] @ body_center + similarity[:3, 3]
                )
                name = f"{frame_id:06d}-{camera}"
                crop.save(out / split / "images" / (name + ".png"))
                accepted.append(
                    {
                        "id": name,
                        "camera": camera,
                        "sample": frame_id,
                        "time_seconds": t,
                        "split": "holdout" if split == "holdout" else "train",
                        "K": K,
                        "c2w": relative.tolist(),
                        "world_from_actor": world_from_actor.tolist(),
                        "width": args.size,
                        "height": args.size,
                    }
                )
        xyz = (
            np.fromfile(args.replay / track["shape"], dtype="<f4").reshape(-1, 6)[:, :3]
            * scale
        )
        _, selected = np.unique(np.floor(xyz / 0.045), axis=0, return_index=True)
        # Colors on the old mesh may use held-out crops. Start with neutral appearance.
        xyz = np.ascontiguousarray(xyz[selected])
        np.savez_compressed(
            out / "training-input/seed.npz",
            xyz=xyz,
            rgb=np.full(xyz.shape, 128, dtype="uint8"),
        )
        if len({(v["camera"], v["split"]) for v in accepted}) != 2 * len(
            track["cameras"]
        ):
            raise ValueError("Missing camera views on one side of the split")
        (out / "training-input/cameras.json").write_text(
            json.dumps({"actor": args.actor, "views": accepted})
        )
        out.rename(args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sequence", "traffic", "replay", "cameras", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--size", type=int, default=224)
    prepare(parser.parse_args())
