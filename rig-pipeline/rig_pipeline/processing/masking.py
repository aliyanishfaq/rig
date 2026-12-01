"""Automatic, normalized actor-removal masks for the supported fixed rig."""

import cv2
import numpy as np

DYNAMIC_COCO = {1, 2, 3, 4, 6, 7, 8}


def atlas_known_fraction(keep):
    """Static support after the provider's exact centered 16:9 integer crop."""
    from PIL import Image

    keep = np.asarray(keep, dtype=bool)
    height, width = keep.shape
    cropped_width = min(width // 16, height // 9) * 16
    cropped_height = cropped_width // 16 * 9
    if cropped_width < 16:
        raise ValueError("Image too small for Atlas crop")
    x, y = (width - cropped_width) // 2, (height - cropped_height) // 2
    cropped = Image.fromarray(keep[y : y + cropped_height, x : x + cropped_width].astype("uint8") * 255)
    return float((np.asarray(cropped.resize((1280, 720), Image.Resampling.NEAREST)) >= 128).mean())


def static_keep_mask(valid, ego, prediction):
    """Retain static pixels; remove silhouettes plus wheel/shadow margins."""
    valid = np.asarray(valid, dtype=bool)
    h, w = valid.shape
    occupied = np.asarray(ego, dtype=np.uint8).copy()
    objects = []
    rectangles = []
    for label, score, mask, box in zip(
        prediction["labels"], prediction["scores"], prediction["masks"], prediction["boxes"]
    ):
        label, score = int(label), float(score)
        if label not in DYNAMIC_COCO or score < 0.35:
            continue
        silhouette = np.asarray(mask.detach().cpu() if hasattr(mask, "detach") else mask).squeeze() >= 0.5
        if silhouette.shape != valid.shape:
            raise ValueError("Detector mask dimensions changed")
        occupied |= silhouette.astype("uint8")
        x0, y0, x1, y1 = [float(v) for v in box]
        sx, top, bottom = w * 55 / 1280, h * 35 / 720, h * 115 / 720
        rectangles.append(
            (
                max(0, int(np.floor(x0 - sx))),
                max(0, int(np.floor(y0 - top))),
                min(w, int(np.ceil(x1 + sx))),
                min(h, int(np.ceil(y1 + bottom))),
            )
        )
        objects.append(
            {
                "coco_class": label,
                "confidence": score,
                "bbox": [x0, y0, x1, y1],
                "silhouette_pixels": int(silhouette.sum()),
            }
        )
    kernel = max(3, int(round(w * 97 / 1280)) | 1)
    occupied = cv2.dilate(occupied, np.ones((kernel, kernel), np.uint8))
    for x0, y0, x1, y1 in rectangles:
        occupied[y0:y1, x0:x1] = 1
    return valid & (occupied == 0), {
        "detections": objects,
        "dilation_kernel_pixels": kernel,
        "valid_fraction": float(valid.mean()),
        "removed_fraction": float(occupied.mean()),
    }


def ego_body_mask(scene, camera_mount, K, width, height, body_offset=(-0.55, 0, 0)):
    """Project the common opaque Tesla exterior into each calibrated lens.

    The recording cameras look through glazing or are attached to the exterior.
    Glazing and cockpit surfaces are therefore excluded from this body occluder.
    Back-face culling prevents interior shells from masking an entire camera.
    This is an approximate calibrated body prior, not learned segmentation.
    """
    mask = np.zeros((height, width), np.uint8)
    rotation, center = camera_mount[:3, :3], camera_mount[:3, 3]
    for node in scene.graph.nodes_geometry:
        matrix, name = scene.graph[node]
        mesh = scene.geometry[name]
        material = getattr(mesh.visual, "material", None)
        label = str(getattr(material, "name", "")).lower()
        if any(t in label for t in ["glass", "window", "cockpit", "doorl2sub31", "doorr2sub31", "doorlintsub400251"]):
            continue
        xyz = (
            np.einsum("ni,ji->nj", np.asarray(mesh.vertices), matrix[:3, :3]) + matrix[:3, 3] + np.asarray(body_offset)
        )
        cam = np.einsum("ni,ij->nj", xyz - center, rotation)
        if not np.isfinite(cam).all():
            raise ValueError("Non-finite projected ego geometry")
        triangles = cam[mesh.faces]
        normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        face = (np.sum(normal * triangles.mean(1), axis=1) < 0) & np.all(triangles[:, :, 2] > 0.08, axis=1)
        triangles = triangles[face]
        if not len(triangles):
            continue
        uv = triangles[:, :, :2] / triangles[:, :, 2:] * np.array([K[0, 0], K[1, 1]]) + K[:2, 2]
        intersects = (
            (uv[:, :, 0].max(1) >= 0)
            & (uv[:, :, 0].min(1) < width)
            & (uv[:, :, 1].max(1) >= 0)
            & (uv[:, :, 1].min(1) < height)
        )
        for polygon in np.rint(np.clip(uv[intersects], -10000, 10000)).astype(np.int32):
            cv2.fillConvexPoly(mask, polygon, 1)
    return cv2.dilate(mask, np.ones((7, 7), np.uint8)).astype(bool)
