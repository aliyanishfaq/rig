"""Extract vehicle instance masks with the published Torchvision COCO checkpoint."""

import argparse
import json
import os
import time
from pathlib import Path

import cv2
from PIL import Image
from sequence import ROOT

VEHICLE_CLASSES = {3: "car", 4: "motorcycle", 6: "bus", 8: "truck"}


def mask_polygon(mask):
    contours, _ = cv2.findContours(
        mask.astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 24:
        return None
    return cv2.approxPolyDP(contour, 0.8, True).reshape(-1, 2).tolist()


def detect(model, path):
    import torch
    from torchvision.transforms.functional import pil_to_tensor

    with Image.open(path) as image:
        pixels = pil_to_tensor(image.convert("RGB")).float().div_(255.0)
    with torch.inference_mode():
        result = model([pixels])[0]
    instances = []
    for label, score, bbox, mask in zip(
        result["labels"], result["scores"], result["boxes"], result["masks"]
    ):
        category = VEHICLE_CLASSES.get(int(label))
        if category is None:
            continue
        polygon = mask_polygon(mask[0].numpy() >= 0.5)
        if not polygon or len(polygon) < 3:
            continue
        instances.append(
            {
                "class_name": category,
                "confidence": round(float(score), 4),
                "bbox": bbox.round().int().tolist(),
                "polygon": polygon,
            }
        )
    return instances


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    args = parser.parse_args()
    os.environ.setdefault("TORCH_HOME", str(ROOT / "data/models/torch"))
    import torch
    from torchvision.models.detection import (
        MaskRCNN_ResNet50_FPN_V2_Weights,
        maskrcnn_resnet50_fpn_v2,
    )

    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    manifest = json.loads((args.sequence / "sequence.json").read_text())
    if manifest["status"] != "frames_ready_calibration_pending":
        raise ValueError("Frame extraction is incomplete")
    model = maskrcnn_resnet50_fpn_v2(
        weights=MaskRCNN_ResNet50_FPN_V2_Weights.COCO_V1,
        min_size=480,
        max_size=840,
        box_score_thresh=0.35,
        rpn_pre_nms_top_n_test=600,
        rpn_post_nms_top_n_test=180,
        box_detections_per_img=40,
    ).eval()
    output = args.sequence / "vehicle-detections"
    output.mkdir(exist_ok=True)
    for camera, details in manifest["cameras"].items():
        path = output / (camera + ".json")
        start = time.monotonic()
        detections = [
            detect(model, args.sequence / sample["image"])
            for sample in details["samples"]
        ]
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(detections))
        temporary.replace(path)
        print(
            f"{camera}: {sum(map(len, detections))} instances in {time.monotonic() - start:.1f}s",
            flush=True,
        )


if __name__ == "__main__":
    main()
