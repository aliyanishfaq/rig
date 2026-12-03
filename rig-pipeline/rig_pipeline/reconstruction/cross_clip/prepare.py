"""Prepare two six-camera observations and a separate midpoint target for each clip."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import pycolmap
from rig_pipeline.reconstruction.photometric.input_geometry import rectification
from PIL import Image
from rig_pipeline.reconstruction.sequence import CAMERAS


def load_lenses(reconstruction):
    rig = next(iter(reconstruction.frames.values()))
    cameras = {}
    for image in reconstruction.images.values():
        if image.frame_id == rig.frame_id:
            cameras[image.name.split("/")[0]] = image.camera
    if set(cameras) != set(CAMERAS):
        raise ValueError("Reference calibration needs all six lenses")
    return cameras


def rectify_image(image, lens, native):
    source = np.asarray(image.convert("RGB"))
    scale = np.array(
        [source.shape[1] / lens.width, source.shape[0] / lens.height], np.float32
    )
    if abs(scale[0] / scale[1] - 1) > 0.007:
        raise ValueError(
            "Source image and calibrated lens have different aspect ratios"
        )
    coords = (native + 0.5) * scale - 0.5
    return cv2.remap(
        source, coords, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT
    ), coords


def prepare(
    sequence,
    destination,
    lenses,
    width,
    height,
    times,
    quarter_views=False,
    mask_folder="masks",
):
    source = json.loads((sequence / "sequence.json").read_text())
    if (
        set(source["cameras"]) != set(CAMERAS)
        or source["status"] != "frames_ready_calibration_pending"
    ):
        raise ValueError(f"Incomplete six-camera source at {sequence}")
    clip = source["segment_id"]
    if clip in {"", ".", ".."} or Path(clip).name != clip:
        raise ValueError(f"Invalid segment ID in {sequence}")
    inputs = destination / "inputs" / clip
    holdout = destination / "holdout" / clip
    for folder in (inputs, holdout):
        folder.mkdir(parents=True, exist_ok=False)
    rows = []
    samples = list(zip(times, ("a", "mid", "b")))
    if quarter_views:
        start, mid, end = times
        samples.extend([((start + mid) / 2, "early"), ((mid + end) / 2, "late")])
    for camera in CAMERAS:
        frames = {s["time_seconds"]: s for s in source["cameras"][camera]["samples"]}
        lens = lenses[camera]
        _, native, valid = rectification(lens, width, height)
        seen = set()
        for time, prefix in samples:
            frame = frames[time]
            original = sequence / frame["image"]
            if (
                frame["source_frame_index"] in seen
                or hashlib.sha256(original.read_bytes()).hexdigest() != frame["sha256"]
            ):
                raise ValueError(
                    f"Duplicate or changed source for {clip}/{camera} at {time}"
                )
            seen.add(frame["source_frame_index"])
            with Image.open(original) as source_image:
                rgb, coords = rectify_image(source_image, lens, native)
            name = f"{prefix}-{camera}.png"
            held = prefix not in {"a", "b"}
            target = holdout if held else inputs
            Image.fromarray(rgb).save(target / name)
            if held:
                mask = np.asarray(
                    Image.open(
                        sequence / mask_folder / camera / (original.name + ".png")
                    )
                )
                static = cv2.remap(mask, coords, None, cv2.INTER_NEAREST)
                Image.fromarray(valid.astype("uint8") * 255).save(
                    holdout / f"valid-{camera}.png"
                )
                mask_name = camera if prefix == "mid" else f"{prefix}-{camera}"
                Image.fromarray(np.where(valid, static, 0).astype("uint8")).save(
                    holdout / f"static-{mask_name}.png"
                )
            rows.append(
                {
                    "file": name,
                    "camera": camera,
                    "time_seconds": time,
                    "source_frame_index": frame["source_frame_index"],
                    "source_pts_seconds": frame["source_pts_seconds"],
                    "source_sha256": frame["sha256"],
                    "split": "holdout" if held else "input",
                }
            )
    return {"segment": clip, "session": source["event_id"], "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "model",
        type=Path,
        help="COLMAP model of the same vehicle, fitted on another event",
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("sequences", type=Path, nargs="+")
    parser.add_argument(
        "--quarter-views",
        action="store_true",
        help="Also reserve the two quarter-time exposures for evaluation",
    )
    parser.add_argument(
        "--times",
        type=float,
        nargs=3,
        default=(2, 3, 4),
        metavar=("LEFT", "MIDDLE", "RIGHT"),
    )
    parser.add_argument("--mask-folder", default="masks")
    args = parser.parse_args()
    a, middle, b = args.times
    if not a < middle < b or not np.isclose((a + b) / 2, middle):
        raise ValueError("The target must be halfway between two distinct input times")
    model = pycolmap.Reconstruction(args.model)
    lenses = load_lenses(model)
    args.output.mkdir(parents=True, exist_ok=True)
    names = ("inputs", "holdout", "provenance.json")
    for name in names:
        if (args.output / name).exists():
            raise FileExistsError(args.output / name)
    with TemporaryDirectory(dir=args.output) as temporary:
        staging = Path(temporary)
        rows = [
            prepare(
                s,
                staging,
                lenses,
                504,
                322,
                args.times,
                args.quarter_views,
                args.mask_folder,
            )
            for s in args.sequences
        ]
        (staging / "provenance.json").write_text(
            json.dumps({"width": 504, "height": 322, "sequences": rows}, indent=2)
            + "\n"
        )
        for name in names:
            (staging / name).rename(args.output / name)


if __name__ == "__main__":
    main()
