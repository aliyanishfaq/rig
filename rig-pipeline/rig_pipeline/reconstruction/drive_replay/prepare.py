"""Rectify six-camera keyframes and keep scored exposures in a separate local directory."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import pycolmap
from rig_pipeline.reconstruction.cross_clip.output import new_event_directory
from rig_pipeline.reconstruction.cross_clip.prepare import load_lenses
from rig_pipeline.reconstruction.drive_replay.geometry import Motion, mounting_poses
from rig_pipeline.reconstruction.drive_replay.stationary import StationaryMotion
from rig_pipeline.reconstruction.photometric.input_geometry import rectification
from rig_pipeline.reconstruction.sequence import CAMERAS
from rig_pipeline.reconstruction.telemetry_timing import MissingTelemetryError


def camera_frames(camera, details, lens, mount, motion, plan, source, stage):
    width, height = 640, 416
    K, native, valid = rectification(lens, width, height)
    context = stage / "inputs" / camera
    targets = stage / "withheld" / camera
    context.mkdir(parents=True)
    targets.mkdir(parents=True)
    cv2.imwrite(str(stage / f"valid-{camera}.png"), valid.astype("uint8") * 255)
    context_ticks, targets_ticks = set(plan["context_ticks"]), set(plan["target_ticks"])
    selected = context_ticks | targets_ticks
    seen, rows = set(), []
    coords = None
    for row in details["samples"]:
        tick = row["sample_id"]
        if tick not in selected:
            continue
        actual = row["source_frame_index"]
        path = source / row["image"]
        if (
            actual in seen
            or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]
        ):
            raise ValueError(f"Invalid source {path.name} for {camera}")
        seen.add(actual)
        rgb = cv2.imread(str(path))
        if coords is None:
            scale = np.array(
                [rgb.shape[1] / lens.width, rgb.shape[0] / lens.height], np.float32
            )
            if abs(scale[0] / scale[1] - 1) > 0.007:
                raise ValueError("Different camera crop or aspect ratio")
            coords = (native + 0.5) * scale - 0.5
        rect = cv2.remap(rgb, coords, None, cv2.INTER_LINEAR)
        folder = context if tick in context_ticks else targets
        if not cv2.imwrite(
            str(folder / f"{tick:03}.jpg"), rect, [cv2.IMWRITE_JPEG_QUALITY, 95]
        ):
            raise OSError("Could not save rectified exposure")
        actual_t = row["source_pts_seconds"] + motion.offsets[camera][0] - motion.start
        rows.append(
            {
                "tick": tick,
                "seconds": actual_t,
                "source_frame": actual,
                "c2w": (motion.pose(actual_t) @ mount).tolist(),
            }
        )
    if {r["tick"] for r in rows} != selected:
        raise ValueError(f"Missing requested exposures in {camera}")
    return camera, {"K": K.tolist(), "mount": mount.tolist(), "frames": rows}


def validate_sampling(plan, sample_rate):
    context, targets = plan["context_ticks"], plan["target_ticks"]
    if sample_rate != plan["camera_sample_hz"]:
        raise ValueError("Extraction and replay clocks have different sample rates")
    if not context or context[0] != 0 or len(context) < 2:
        raise ValueError("A replay requires at least two source times starting at zero")
    if set(context) & set(targets):
        raise ValueError("Target and source timestamps overlap")
    if list(context) != list(range(0, context[-1] + 1, 2)) or sample_rate != 8:
        raise ValueError(
            "This replay uses 4 Hz source times on an 8 Hz extraction clock"
        )
    if len(set(targets)) != len(targets) or any(
        t <= 0 or t >= context[-1] for t in targets
    ):
        raise ValueError("Each target must have distinct neighboring source times")


def build(run, sequence, lenses, mounts, split):
    meta = json.loads((sequence / "sequence.json").read_text())
    if meta["status"] != "frames_ready_calibration_pending" or set(
        meta["cameras"]
    ) != set(CAMERAS):
        raise ValueError("Incomplete six-camera input")
    validate_sampling(split, meta["sample_rate"])
    try:
        motion = Motion(meta)
    except MissingTelemetryError:
        motion = StationaryMotion(meta, sequence, split["context_ticks"])
    with new_event_directory(run / meta["segment_id"]) as stage:
        stage.mkdir()
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [
                pool.submit(
                    camera_frames,
                    c,
                    meta["cameras"][c],
                    lenses[c],
                    mounts[c],
                    motion,
                    split,
                    sequence,
                    stage,
                )
                for c in CAMERAS
            ]
            cameras = dict(j.result() for j in jobs)
        data = {
            "event": meta["event_id"],
            "segment": meta["segment_id"],
            "width": 640,
            "height": 416,
            "context_ticks": split["context_ticks"],
            "target_ticks": split["target_ticks"],
            "tick_hz": split["camera_sample_hz"],
            "cameras": cameras,
            "motion": motion.diagnostics(split["duration_seconds"]),
        }
        (stage / "rig.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data["motion"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("run", "lenses", "prior"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("sequences", type=Path, nargs="+")
    args = parser.parse_args()
    split = json.loads((args.run / "split.json").read_text())
    model = pycolmap.Reconstruction(args.lenses)
    lenses = load_lenses(model)
    mounts = mounting_poses(args.prior)
    for path in args.sequences:
        print(path.name, build(args.run, path, lenses, mounts, split), flush=True)


if __name__ == "__main__":
    main()
