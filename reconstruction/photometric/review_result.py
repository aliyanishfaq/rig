"""Compare held-out camera images and score the vehicle fit on observed foreground pixels."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def font(size):
    try:
        return ImageFont.truetype("Arial.ttf", size)
    except OSError:
        return ImageFont.load_default(size=size)


def write_sheet(output, rows, names, width):
    with Image.open(rows[0][1][0]) as first:
        height = int(width * first.height / first.width)
    margin, label, header = 12, 30, 42
    sheet = Image.new(
        "RGB",
        ((width + margin) * len(names) + margin, header + len(rows) * (height + label)),
        "#182023",
    )
    draw = ImageDraw.Draw(sheet)
    for x, name in enumerate(names):
        draw.text((margin + x * (width + margin), 8), name, font=font(20), fill="white")
    for y, (title, paths) in enumerate(rows):
        top = header + y * (height + label)
        draw.text((margin, top + 2), title, font=font(17), fill="#c6d7d7")
        for col, path in enumerate(paths):
            with Image.open(path) as photo:
                if "A" in photo.getbands():
                    neutral = Image.new("RGBA", photo.size, (33, 38, 46, 255))
                    photo = Image.alpha_composite(neutral, photo)
                resized = photo.convert("RGB").resize(
                    (width, height), Image.Resampling.LANCZOS
                )
            sheet.paste(resized, (margin + col * (width + margin), top + label))
    sheet.save(output, quality=94)


def scene_sheet(run, trained, output):
    views = json.loads((run / "training-input/cameras.json").read_text())["views"]
    samples = sorted({view["sample"] for view in views if view["split"] == "holdout"})
    sample = samples[len(samples) // 2]
    ordered = sorted(
        (v for v in views if v["sample"] == sample),
        key=lambda v: [
            "front",
            "back",
            "left_pillar",
            "right_pillar",
            "left_repeater",
            "right_repeater",
        ].index(v["camera"]),
    )
    rows = []
    for v in ordered:
        name = v["id"] + ".png"
        rows.append(
            (
                v["camera"].replace("_", " ").title(),
                [
                    run / "holdout/images" / name,
                    run / "legacy/renders" / name,
                    trained / "renders" / name,
                ],
            )
        )
    write_sheet(
        output,
        rows,
        ["Recorded frame", "Rig before training", "Rig after training"],
        400,
    )


def actor_review(root, output):
    views = json.loads((root / "training-input/cameras.json").read_text())["views"]
    rows, records = [], []
    held = [v for v in views if v["split"] == "holdout"]
    inputs = [v for v in views if v["split"] == "train"]
    for v in held:
        name = v["id"] + ".png"
        truth_path = root / "holdout/images" / name
        nearest = min(
            (t for t in inputs if t["camera"] == v["camera"]),
            key=lambda t: (
                abs(t["time_seconds"] - v["time_seconds"]),
                t["time_seconds"],
            ),
        )
        prior = root / "training-input/images" / (nearest["id"] + ".png")
        gt = np.asarray(Image.open(truth_path).convert("RGBA"))
        subject = gt[..., 3] > 127
        valid = ~((gt[..., 3] == 0) & (gt[..., 0] == 255) & (gt[..., 2] == 255))
        methods = {}
        for method, path in [
            ("seed", root / "trained/baseline" / name),
            ("legacy", root / "legacy" / name),
            ("trained", root / "trained/renders" / name),
            ("nearest_crop", prior),
        ]:
            im = np.asarray(Image.open(path))
            if method == "nearest_crop":
                pix = im[..., :3].astype(float) * (im[..., 3:4] / 255) + np.array(
                    [33, 38, 46]
                ) * (1 - im[..., 3:4] / 255)
                silhouette = im[..., 3] > 127
            else:
                pix = im[..., :3]
                silhouette = (
                    np.asarray(Image.open(path.with_name(path.stem + "-alpha.png")))
                    > 127
                )
            error = ((pix.astype(float) - gt[..., :3].astype(float)) / 255)[subject]
            mse = (error**2).mean()
            iou = ((subject & silhouette) & valid).sum() / (
                (subject | silhouette) & valid
            ).sum()
            methods[method] = {
                "subject_psnr_db": float(-10 * np.log10(max(mse, 1e-12))),
                "silhouette_iou": float(iou),
            }
        records.append(
            {
                "id": v["id"],
                "camera": v["camera"],
                "nearest_id": nearest["id"],
                **methods,
            }
        )
    for camera in sorted({v["camera"] for v in held}):
        candidates = [v for v in held if v["camera"] == camera]
        selected = [
            candidates[len(candidates) // 3],
            candidates[len(candidates) * 2 // 3],
        ]
        for v in selected:
            name = v["id"] + ".png"
            rows.append(
                (
                    f"{camera.replace('_', ' ').title()} · {v['time_seconds']:.2f} s",
                    [
                        root / "holdout/images" / name,
                        root / "legacy" / name,
                        root / "trained/renders" / name,
                    ],
                )
            )
    write_sheet(
        output / "vehicle-comparison.jpg",
        rows,
        ["Recorded crop", "Previous Rig vehicle", "Learned vehicle"],
        240,
    )
    metrics = {
        name: {
            key: float(np.mean([v[name][key] for v in records]))
            for key in records[0][name]
        }
        for name in ("seed", "legacy", "trained", "nearest_crop")
    }
    (output / "vehicle-metrics.json").write_text(
        json.dumps({"mean": metrics, "views": records}, indent=2)
    )
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--static-trained", type=Path)
    parser.add_argument("--actor-run", type=Path)
    args = parser.parse_args()
    if args.static_trained:
        scene_sheet(
            args.run, args.static_trained, args.output / "street-comparison.jpg"
        )
    if args.actor_run:
        actor_review(args.actor_run, args.output)
