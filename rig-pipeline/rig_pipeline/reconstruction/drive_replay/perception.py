"""COCO vehicle masks shared by Standard and Ultra processing."""

import torch
from rig_pipeline.reconstruction.car_detections import VEHICLE_CLASSES, mask_polygon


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
