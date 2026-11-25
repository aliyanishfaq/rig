"""Collect static appearance matches without consulting a pose or lens parameter."""

import argparse
import json
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from learned_matches import NEIGHBORS
from PIL import Image
from sequence import ROOT


def same_time_schedule(sequence):
    metadata = json.loads((sequence / "sequence.json").read_text())
    training = json.loads((sequence / "learned-matches" / "report.json").read_text())
    used = {sample["image"] for sample in training["frames"]}
    by_time = {}
    for camera, clip in metadata["cameras"].items():
        for sample in clip["samples"]:
            if sample["image"] not in used:
                by_time.setdefault(sample["time_seconds"], {})[camera] = str(
                    Path(sample["image"]).relative_to("images")
                )
    for stamp, views in sorted(by_time.items()):
        for first, second in sorted(sorted(pair) for pair in NEIGHBORS):
            if first in views and second in views:
                yield f"{stamp:05.1f}-{first}-{second}", views[first], views[second]


def run(sequence, schedule, output):
    os.environ.setdefault("TORCH_HOME", str(ROOT / "data/models/torch"))
    import torch
    from lightglue import LightGlue, SuperPoint
    from lightglue.utils import load_image

    torch.set_num_threads(3)
    torch.mps.set_per_process_memory_fraction(0.25)
    detector = SuperPoint(max_num_keypoints=4096).eval().to("mps")
    matcher = (
        LightGlue(
            features="superpoint", flash=False, width_confidence=-1, depth_confidence=-1
        )
        .eval()
        .to("mps")
    )

    @lru_cache(maxsize=16)
    def features(name):
        image = load_image(str(sequence / "images" / name)).to("mps")
        raw = detector.extract(image, resize=None)
        pixel = np.rint(raw["keypoints"][0].cpu().numpy()).astype(int)
        mask = np.asarray(Image.open(sequence / "masks" / (name + ".png")))
        keep = np.flatnonzero(
            mask[
                pixel[:, 1].clip(0, mask.shape[0] - 1),
                pixel[:, 0].clip(0, mask.shape[1] - 1),
            ]
        )
        scores = raw["keypoint_scores"][0].cpu().numpy()
        keep = keep[np.argsort(scores[keep])[-1536:]]
        return {
            key: value[:, keep]
            if key in ("keypoints", "keypoint_scores", "descriptors")
            else value
            for key, value in raw.items()
        }

    output.mkdir(exist_ok=False)
    count = 0
    with torch.inference_mode():
        for i, (key, a, b) in enumerate(schedule):
            fa, fb = features(a), features(b)
            result = matcher({"image0": fa, "image1": fb})
            pairs = result["matches"][0].cpu().numpy()
            xy0 = fa["keypoints"][0].cpu().numpy()[pairs[:, 0]] + 0.5
            xy1 = fb["keypoints"][0].cpu().numpy()[pairs[:, 1]] + 0.5
            np.savez_compressed(
                output / (key + ".npz"),
                xy0=xy0,
                xy1=xy1,
                ids=pairs,
                confidence=result["scores"][0].cpu().numpy(),
            )
            count += len(pairs)
            if i % 20 == 0:
                print("image pairs", i + 1, "matches", count, flush=True)
    report = {
        "status": "ready",
        "pairs": len(schedule),
        "matches": count,
        "detector": "SuperPoint native resolution",
        "matcher": "LightGlue default threshold",
        "mask": "static semantic masks",
    }
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument(
        "--cross-time",
        action="store_true",
        help="Use the disjoint turn odometry schedule",
    )
    parser.add_argument(
        "--turn-odometry",
        action="store_true",
        help="Collect front and later pillar matches before fitting independent front odometry",
    )
    args = parser.parse_args()
    if args.turn_odometry:
        sequence = json.loads((args.sequence / "sequence.json").read_text())
        available = set(sequence["cameras"])
        stems = [
            int(Path(s["image"]).stem) for s in sequence["cameras"]["front"]["samples"]
        ]
        schedule = [
            (f"{a:06d}-{camera}-{b:06d}", f"front/{a:06d}.jpg", f"{camera}/{b:06d}.jpg")
            for a in stems
            for b in stems
            if 0 < (b - a) / sequence["sample_rate"] <= 4
            for camera in sorted(available & {"front", "left_pillar", "right_pillar"})
        ]
        output = args.sequence / "front-turn-learned" / "learned-pairs"
        output.parent.mkdir(exist_ok=True)
    elif args.cross_time:
        base = args.sequence / "front-turn-transfer"
        schedule = json.loads((base / "turn-schedule.json").read_text())
        output = base / "learned-pairs"
    else:
        schedule = list(same_time_schedule(args.sequence))
        output = args.sequence / "calibration-pairs"
    run(args.sequence, schedule, output)


if __name__ == "__main__":
    main()
