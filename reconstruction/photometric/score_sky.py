"""Measure frozen-field occupancy on independent, confidence-eroded held-out sky rays."""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
import pycolmap
from input_geometry import interior_sky, rectification
from PIL import Image


def create_masks(sequence, root):
    manifest = json.loads((root / "training-input/cameras.json").read_text())
    model = pycolmap.Reconstruction(sequence / "rig-opencv/model")
    images = {i.name: i for i in model.images.values()}
    masks = root / "holdout/sky"
    masks.mkdir(exist_ok=True)
    calibrations = {}
    for row in manifest["views"]:
        if row["split"] != "holdout":
            continue
        name = f"{row['camera']}/{row['sample']:06d}.jpg"
        image = images[name]
        if image.camera_id not in calibrations:
            calibrations[image.camera_id] = rectification(
                model.cameras[image.camera_id], row["width"], row["height"]
            )
        K, native, valid = calibrations[image.camera_id]
        if not np.allclose(K, row["K"]):
            raise ValueError(f"Incorrect rectification for {row['id']}")
        codes = np.asarray(
            Image.open(sequence / "world-semantics/labels" / (name + ".png"))
        )
        codes = cv2.remap(
            codes,
            native,
            None,
            cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=255,
        )
        sky = interior_sky(codes, valid)
        Image.fromarray(sky * 255).save(masks / (row["id"] + ".png"))
    return masks


def score(masks, alpha):
    total = 0
    alpha_sum = 0.0
    opaque = 0
    rows = {}
    for file in sorted(masks.glob("*.png")):
        valid = np.asarray(Image.open(file)) > 0
        rendered = np.asarray(Image.open(alpha / file.name).convert("L"))
        if valid.shape != rendered.shape:
            raise ValueError(f"Different alpha dimensions for {file.name}")
        values = rendered[valid].astype(np.float64) / 255
        total += values.size
        alpha_sum += values.sum()
        opaque += int((values > 0.5).sum())
        rows[file.stem] = {
            "n": int(values.size),
            "mean_alpha": float(values.mean()) if values.size else None,
            "fraction_above_0_5": float(np.mean(values > 0.5)) if values.size else None,
        }
    if total == 0:
        raise ValueError("No masked sky pixels")
    return {
        "pixels": total,
        "pooled_mean_sky_alpha": alpha_sum / total,
        "pooled_fraction_above_0_5": opaque / total,
        "views": rows,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("--primary-sequence", type=Path)
    ap.add_argument("--method", action="append", default=[])
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    masks = (
        create_masks(args.primary_sequence, args.root)
        if args.primary_sequence
        else args.root / "holdout/sky"
    )
    scores = {}
    results = {
        "definition": "9x9 eroded SegFormer class 10 inside valid recorded source support. Opacity is 8-bit predicted geometry alpha/255. Pooled across all held-out pixels, so sky-free images contribute no weight.",
        "methods": scores,
    }
    for item in args.method:
        method, dir = item.split("=", 1)
        scores[method] = score(masks, Path(dir))
        print(method, {k: v for k, v in scores[method].items() if k != "views"})
    args.output.write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")
