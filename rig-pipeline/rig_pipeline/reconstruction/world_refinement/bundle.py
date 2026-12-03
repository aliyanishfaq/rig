"""Center a calibrated six-camera replay in metric space and prepare image supervision."""

import argparse
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
from rig_pipeline.reconstruction.cross_clip.output import new_event_directory
from rig_pipeline.reconstruction.drive_replay.surfaces import MAP_VERTEX
from rig_pipeline.reconstruction.sequence import CAMERAS


def centered_rig(rig):
    cameras = rig["cameras"]
    if set(cameras) != set(CAMERAS):
        raise ValueError("A complete six-camera rig is required")
    first = min(cameras["front"]["frames"], key=lambda f: f["tick"])
    mounts = [np.asarray(cameras[c]["mount"]) for c in CAMERAS]
    for matrix in mounts:
        rotation = matrix[:3, :3]
        if not np.allclose(
            rotation.T @ rotation, np.eye(3), atol=1e-4
        ) or not np.isclose(np.linalg.det(rotation), 1):
            raise ValueError("Invalid calibrated camera mount")
    world_from_rig = np.asarray(first["c2w"]) @ np.linalg.inv(cameras["front"]["mount"])
    centers = np.array([(world_from_rig @ m)[:3, 3] for m in mounts])
    return centers.mean(axis=0)


def shift_pose(transform, origin):
    pose = np.array(transform, dtype=float)
    pose[:3, 3] -= origin
    return pose.tolist()


def static_mask(valid, objects):
    mask = valid.copy()
    occupied = np.zeros_like(mask)
    for obj in objects:
        polygon = np.asarray(obj["polygon"], dtype=np.int32)
        if len(polygon) >= 3:
            cv2.fillPoly(occupied, [polygon], 255)
    # Uncertain silhouettes can otherwise leave outlines of traffic on the street.
    mask[cv2.dilate(occupied, np.ones((9, 9), np.uint8)) != 0] = 0
    return mask


def build(archive, replay, output, stride=2, evaluation_stride=4, perception=None):
    rig = json.loads((archive / "rig.json").read_text())
    origin = centered_rig(rig)
    context = rig["context_ticks"]
    if stride < 1 or evaluation_stride < 1:
        raise ValueError("Sampling strides must be positive")
    source = set(context[::stride])
    reserved = set(rig["target_ticks"][::evaluation_stride])
    if source & reserved:
        raise ValueError("Training and evaluation timestamps overlap")
    poses, rows = {}, []
    with new_event_directory(output) as stage:
        for sub in ("images", "masks"):
            (stage / sub).mkdir(parents=True)
        for name in CAMERAS:
            cam = rig["cameras"][name]
            valid = cv2.imread(str(archive / f"valid-{name}.png"), cv2.IMREAD_GRAYSCALE)
            if valid is None:
                raise ValueError(f"Missing rectification validity for {name}")
            masks_root = perception or replay / "frames"
            detections = json.loads((masks_root / name / "instances.json").read_text())
            frames = []
            for frame in cam["frames"]:
                tick = frame["tick"]
                c2w = shift_pose(frame["c2w"], origin)
                frames.append(
                    {
                        "tick": tick,
                        "t": frame["seconds"],
                        "source_frame": frame["source_frame"],
                        "c2w": c2w,
                    }
                )
                if tick not in source | reserved:
                    continue
                key = f"{tick:03}-{name}"
                row = {
                    "id": key,
                    "camera": name,
                    "sample": tick,
                    "time_seconds": frame["seconds"],
                    "width": rig["width"],
                    "height": rig["height"],
                    "K": cam["K"],
                    "c2w": c2w,
                }
                if tick in source:
                    row.update(
                        split="train",
                        image=f"images/{key}.jpg",
                        mask=f"masks/{key}.png",
                    )
                    shutil.copyfile(
                        archive / "inputs" / name / f"{tick:03}.jpg",
                        stage / row["image"],
                    )
                    mask = static_mask(valid, detections[f"{tick:03}"])
                    if not cv2.imwrite(str(stage / row["mask"]), mask):
                        raise OSError(row["mask"])
                else:
                    row["split"] = "holdout"
                rows.append(row)
            poses[name] = {"K": cam["K"], "mount": cam["mount"], "frames": frames}
        if not reserved:
            # Fitter evaluates this unscored pose only. It sees no target imagery.
            probe = {k: v for k, v in rows[0].items() if k not in {"image", "mask"}}
            probe.update(id="virtual-probe", split="holdout")
            matrix = np.array(probe["c2w"])
            matrix[:3, 3] += 0.4 * matrix[:3, 0]
            probe["c2w"] = matrix.tolist()
            rows.append(probe)
        points = np.fromfile(replay / "world.bin", dtype=MAP_VERTEX)
        if not len(points):
            raise ValueError("No static points supported at multiple exposure times")
        np.savez_compressed(
            stage / "seed.npz",
            xyz=(points["xyz"] - origin).astype("f4"),
            rgb=points["color"][:, :3],
        )
        (stage / "cameras.json").write_text(
            json.dumps({"views": rows}, separators=(",", ":"))
        )
        calibration = {
            "event": rig["event"],
            "segment": rig["segment"],
            "width": rig["width"],
            "height": rig["height"],
            "tick_hz": rig["tick_hz"],
            "context_ticks": context,
            "evaluation_ticks": sorted(reserved),
            "world_origin": origin.tolist(),
            "origin_basis": "Centroid of six fixed optical centers at first front exposure",
            "axes": "x forward, y left, z up, metres",
            "motion": rig["motion"],
            "cameras": poses,
        }
        (stage / "calibration.json").write_text(
            json.dumps(calibration, separators=(",", ":"))
        )
    print(
        f"{len(source) * 6} real training views, {len(reserved) * 6} reserved photos, {len(points):,} metric seeds"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "replay", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--perception", type=Path)
    args = parser.parse_args()
    build(args.archive, args.replay, args.output, perception=args.perception)
