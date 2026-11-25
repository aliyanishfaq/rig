"""Score real held-out photos with fixed image-space masks and temporal-difference errors."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def load_rgb(path):
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"))


def load_mask(path):
    with Image.open(path) as image:
        return np.asarray(image.convert("L")) > 127


def masked_metrics(reference, prediction, mask, static):
    if (
        reference.shape != prediction.shape
        or reference.shape[:2] != static.shape
        or not static.any()
    ):
        raise ValueError("Prediction dimensions or mask differ from target")
    x, y = reference.astype(np.float64), prediction.astype(np.float64)
    squared_error = np.mean((x - y) ** 2, axis=2)

    def score_psnr(domain):
        mse = squared_error[domain].mean()
        return float(10 * np.log10(255**2 / mse)) if mse > 0 else 120.0

    def gaussian(arr):
        return cv2.GaussianBlur(arr, (11, 11), 1.5)

    a, b = gaussian(x), gaussian(y)
    vx, vy = gaussian(x * x) - a * a, gaussian(y * y) - b * b
    covariance = gaussian(x * y) - a * b
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ssim = np.mean(
        (2 * a * b + c1)
        * (2 * covariance + c2)
        / ((a * a + b * b + c1) * (vx + vy + c2)),
        axis=2,
    )

    def masked_ssim(domain):
        centers = (
            cv2.erode(
                domain.astype("uint8"),
                np.ones((11, 11), np.uint8),
                borderType=cv2.BORDER_CONSTANT,
                borderValue=0,
            )
            != 0
        )
        if not centers.any():
            raise ValueError("No full SSIM windows inside scoring mask")
        return float(ssim[centers].mean())

    return {
        "static_psnr_db": score_psnr(static),
        "static_ssim": masked_ssim(static),
        "valid_psnr_db": score_psnr(mask),
        "valid_ssim": masked_ssim(mask),
    }


def summarize(rows, field):
    keys = set.intersection(*(set(x[field]) for x in rows))
    return {k: float(np.mean([r[field][k] for r in rows])) for k in sorted(keys)}


def score(root, methods, alpha_dirs, output, evaluation=None):
    training = root / "training-input"
    target = (evaluation or root) / "holdout"
    manifest = json.loads((training / "cameras.json").read_text())
    pts = {
        r["id"]: r["source_mp4_pts_seconds"]
        for r in json.loads((root / "provenance.json").read_text())["samples"]
    }
    anchors = [v for v in manifest["views"] if v["split"] == "train"]
    if evaluation:
        manifest = json.loads((evaluation / "cameras-for-render.json").read_text())
        pts.update(
            {
                r["id"]: r["source_mp4_pts_seconds"]
                for r in json.loads((evaluation / "provenance.json").read_text())[
                    "samples"
                ]
            }
        )
    held = sorted(
        (v for v in manifest["views"] if v["split"] == "holdout"),
        key=lambda v: (v["camera"], v["sample"]),
    )
    per_method = {
        "repeat_nearest": {"views": [], "temporal": []},
        "repeat_previous": {"views": [], "temporal": []},
        **{k: {"views": [], "temporal": []} for k in methods},
    }
    for method, records in per_method.items():
        prev = None
        for v in held:
            vid, cam = v["id"], v["camera"]
            path = target / "images" / f"{vid}.png"
            real = load_rgb(path)
            static = load_mask(target / "masks" / f"{vid}.png")
            valid = load_mask(target / "valid" / f"{vid}.png")
            ref = min(
                (
                    a
                    for a in anchors
                    if a["camera"] == cam
                    and (method != "repeat_previous" or pts[a["id"]] < pts[vid])
                ),
                key=lambda a: (abs(pts[a["id"]] - pts[vid]), a["time_seconds"]),
            )
            pred_path = (
                training / ref["image"]
                if method in ("repeat_nearest", "repeat_previous")
                else methods[method] / f"{vid}.png"
            )
            est = load_rgb(pred_path)
            entry = {
                "id": vid,
                "camera": cam,
                "sample": v["sample"],
                "time_seconds": v["time_seconds"],
                "source_mp4_pts_seconds": pts[vid],
                "static_pixels": int(static.sum()),
                "metrics": masked_metrics(real, est, valid, static),
            }
            if method in ("repeat_nearest", "repeat_previous"):
                entry.update(
                    source_id=ref["id"],
                    source_delta_seconds=round(pts[ref["id"]] - pts[vid], 5),
                )
            if method in alpha_dirs:
                opaque = load_mask(alpha_dirs[method] / f"{vid}.png")
                entry["metrics"]["opaque_static_fraction"] = float(
                    opaque[static].mean()
                )
            records["views"].append(entry)
            if prev is not None and prev[0]["camera"] == cam:
                old_view, old_real, old_est, old_static = prev
                overlap = static & old_static
                observed = real.astype(np.int16) - old_real.astype(np.int16)
                predicted = est.astype(np.int16) - old_est.astype(np.int16)
                delta_mae = np.abs(predicted - observed)[overlap].mean() / 255
                records["temporal"].append(
                    {
                        "camera": cam,
                        "interval_seconds": v["time_seconds"]
                        - old_view["time_seconds"],
                        "start": old_view["id"],
                        "end": vid,
                        "pixels": int(overlap.sum()),
                        "change_mae": float(delta_mae),
                    }
                )
            prev = v, real, est, static
        records["mean"] = summarize(records["views"], "metrics")
        grouped = defaultdict(list)
        for row in records["views"]:
            grouped[row["camera"]].append(row)
        records["per_camera"] = {
            c: summarize(rows, "metrics") for c, rows in grouped.items()
        }
        changes = [r["change_mae"] for r in records["temporal"]]
        records["mean_static_temporal_change_mae"] = (
            float(np.mean(changes)) if changes else None
        )
    result = {
        "width": held[0]["width"],
        "height": held[0]["height"],
        "held_count": len(held),
        "methods": per_method,
        "metrics": "Each image has equal weight. PSNR in uint8 sRGB across channels; capped at 120 dB for identical images. SSIM uses RGB per-channel Gaussian 11x11, sigma 1.5, population covariance; every window pixel must be inside the ground-truth mask. Static masks exclude sky/traffic, eroded boundaries and the source pipeline's vehicle-body bottom border; valid metrics also include sky and actors. Score includes uncovered render pixels.",
        "temporal_protocol": "Mean absolute error of change in RGB values from one held-out time to the next, divided by 255, on pixel positions with static target labels at both endpoints. Camera motion is included; this only measures image-plane change at the sampled cadence.",
    }
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for label, r in per_method.items():
        print(
            label,
            r["mean"],
            "temporal",
            r["mean_static_temporal_change_mae"],
            flush=True,
        )


def parse_paths(items):
    values = {}
    for item in items:
        label, sep, path = item.partition("=")
        if (
            not sep
            or not label
            or not path
            or label in values
            or label in ("repeat_nearest", "repeat_previous")
        ):
            raise ValueError("Expected unique named method in name=directory format")
        values[label] = Path(path)
    return values


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--method", action="append", default=[], metavar="NAME=RENDER_DIR"
    )
    parser.add_argument(
        "--alpha", action="append", default=[], metavar="NAME=ALPHA_DIR"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--evaluation", type=Path, help="Separate off-grid pose, RGB and mask folder"
    )
    args = parser.parse_args()
    score(
        args.root,
        parse_paths(args.method),
        parse_paths(args.alpha),
        args.output,
        args.evaluation,
    )
