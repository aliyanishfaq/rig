"""Predict metric depth and COCO vehicle masks for context frames on one GPU."""

import argparse
import json
from contextlib import nullcontext
from pathlib import Path

import cv2
import numpy as np
import torch
from car_detections import VEHICLE_CLASSES, mask_polygon
from cross_clip.output import new_event_directory
from PIL import Image
from sequence import CAMERAS
from torch.nn import functional

MODEL = "depth-anything/Depth-Anything-V2-Metric-Outdoor-Small-hf"
REVISION = "fd2c22027eaf20374204f14099b8341e1925ad39"


def vehicle_model(device):
    from torchvision.models.detection import (
        MaskRCNN_ResNet50_FPN_V2_Weights,
        maskrcnn_resnet50_fpn_v2,
    )

    return (
        maskrcnn_resnet50_fpn_v2(
            weights=MaskRCNN_ResNet50_FPN_V2_Weights.COCO_V1,
            min_size=480,
            max_size=840,
            box_score_thresh=0.35,
            rpn_pre_nms_top_n_test=600,
            rpn_post_nms_top_n_test=180,
            box_detections_per_img=40,
        )
        .to(device)
        .eval()
    )


def vehicle_instances(result):
    keep = torch.zeros_like(result["labels"], dtype=torch.bool)
    for label in VEHICLE_CLASSES:
        keep |= result["labels"] == label
    labels, scores, boxes, masks = [
        result[k][keep].detach().cpu() for k in ("labels", "scores", "boxes", "masks")
    ]
    objects = []
    for label, score, box, mask in zip(labels, scores, boxes, masks):
        polygon = mask_polygon(mask[0].numpy() >= 0.5)
        if polygon and len(polygon) >= 3:
            objects.append(
                {
                    "class_name": VEHICLE_CLASSES[int(label)],
                    "confidence": round(float(score), 4),
                    "bbox": box.round().int().tolist(),
                    "polygon": polygon,
                }
            )
    return objects


@torch.inference_mode()
def process_camera(paths, dest, detector, device, processor=None, depth_model=None):
    from torchvision.transforms.functional import to_tensor

    dest.mkdir(parents=True, exist_ok=False)
    objects = {}
    batch_size = 6 if device == "cuda" else 1
    for offset in range(0, len(paths), batch_size):
        batch = paths[offset : offset + batch_size]
        images = [Image.open(p).convert("RGB") for p in batch]
        if depth_model is not None:
            inputs = processor(images=images, return_tensors="pt").to(device)
            mixed_precision = (
                torch.autocast(device_type="cuda", dtype=torch.float16)
                if device == "cuda"
                else nullcontext()
            )
            with mixed_precision:
                depths = depth_model(**inputs).predicted_depth.float()
            w, h = images[0].size
            depths = functional.interpolate(
                depths[:, None], size=(h, w), mode="bicubic", align_corners=False
            )[:, 0]
            if not depths.isfinite().all():
                raise ValueError("Invalid predicted depth")
            for path, depth in zip(batch, depths.float().cpu().numpy()):
                encoded = np.rint(np.clip(depth, 0.1, 100) * 100).astype(np.uint16)
                if not cv2.imwrite(
                    str(dest / (path.stem + ".png")),
                    encoded,
                    [cv2.IMWRITE_PNG_COMPRESSION, 3],
                ):
                    raise OSError("Could not encode depth")
        predictions = detector([to_tensor(im).to(device) for im in images])
        objects.update(
            {p.stem: vehicle_instances(row) for p, row in zip(batch, predictions)}
        )
    (dest / "instances.json").write_text(
        json.dumps(objects, separators=(",", ":")) + "\n"
    )
    return sum(len(r) for r in objects.values())


def main():
    import os

    from sequence import ROOT

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--evaluation-masks",
        action="store_true",
        help="Score withheld frames on CPU in a separate process",
    )
    parser.add_argument("--segments", nargs="+")
    args = parser.parse_args()
    torch.set_num_threads(4)
    cv2.setNumThreads(1)
    device = (
        "cuda" if torch.cuda.is_available() and not args.evaluation_masks else "cpu"
    )
    if device == "cpu":
        os.environ.setdefault("HF_HOME", str(ROOT / "data/models/huggingface"))
        os.environ.setdefault("TORCH_HOME", str(ROOT / "data/models/torch"))
    detector = vehicle_model(device)
    if args.evaluation_masks:
        processor = depth = None
    else:
        from transformers import AutoImageProcessor, AutoModelForDepthEstimation

        processor = AutoImageProcessor.from_pretrained(
            MODEL, revision=REVISION, use_fast=False
        )
        depth = (
            AutoModelForDepthEstimation.from_pretrained(MODEL, revision=REVISION)
            .to(device)
            .eval()
        )
    args.output.mkdir(parents=True, exist_ok=True)
    segments = args.segments or sorted(
        p.name for p in args.input.glob("segment-*") if p.is_dir()
    )
    for name in segments:
        sub = "withheld" if args.evaluation_masks else "inputs"
        for camera in CAMERAS:
            paths = sorted((args.input / name / sub / camera).glob("*.jpg"))
            if not paths:
                raise ValueError(f"Missing {sub} for {name}/{camera}")
            dest = args.output / name / camera
            if (dest / "instances.json").exists():
                raise FileExistsError(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with new_event_directory(dest) as stage:
                count = process_camera(paths, stage, detector, device, processor, depth)
            print(name, camera, len(paths), count, flush=True)


if __name__ == "__main__":
    main()
