"""Estimate visible wheel-ground contacts for image tracks on a measured road plane."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .scene import world_rays


@dataclass
class Observation:
    time: float
    camera: str
    identifier: str
    label: str
    image: Path
    bbox: np.ndarray
    polygon: np.ndarray
    confidence: float
    contact: np.ndarray
    position: np.ndarray
    distance: float
    width: float
    area: int
    size: tuple


def mask_region(polygon, image_size):
    low = np.maximum(0, np.floor(polygon.min(axis=0)).astype(int))
    high = np.minimum(image_size, np.ceil(polygon.max(axis=0)).astype(int) + 1)
    if np.any(high <= low):
        return None, low
    image = Image.new("L", tuple(high - low))
    ImageDraw.Draw(image).polygon([tuple(p) for p in polygon - low], fill=1)
    return np.asarray(image, dtype=bool), low


def collect_observations(data, folder, scene, plane):
    normal, offset, height = plane
    size = (data["image_width"], data["image_height"])
    tracks, rejected = defaultdict(list), Counter()
    for frame in data["frames"]:
        t = frame["time_seconds"]
        for camera, view in frame["cameras"].items():
            lens, rotation, center = scene.camera_pose(camera, t)
            altitude = float(center @ normal + offset)
            for item in view["instances"]:
                polygon = np.asarray(item["polygon"])
                if polygon.ndim != 2 or len(polygon) < 3:
                    rejected["empty silhouette"] += 1
                    continue
                mask, low = mask_region(polygon, size)
                if mask is None or mask.sum() < 100:
                    rejected["too few observed pixels"] += 1
                    continue
                yy, xx = np.nonzero(mask)
                if low[1] + yy.max() >= size[1] - 3:
                    rejected["contact outside image"] += 1
                    continue
                bottom = yy >= np.quantile(yy, 0.95)
                contact = low + np.array([np.median(xx[bottom]), np.quantile(yy, 0.99)])
                rays = world_rays(
                    lens, rotation, [contact, contact + [max(3, np.ptp(xx)), 0]], size
                )
                slope = float(rays[0] @ normal)
                if not np.isfinite(rays).all() or slope >= -0.01:
                    rejected["above road horizon"] += 1
                    continue
                distance = -altitude / slope
                position = center + distance * rays[0]
                width = max(distance * np.linalg.norm(rays[1] - rays[0]), 0.01)
                if not (
                    0.4 * height < np.linalg.norm(position - center) < 65 * height
                    and 0.2 * height < width < 20 * height
                ):
                    rejected["unstable contact range or width"] += 1
                    continue
                tracks[item["track_id"]].append(
                    Observation(
                        t,
                        camera,
                        item["track_id"],
                        item["class_name"],
                        folder / view["image"],
                        np.asarray(item["bbox"]),
                        polygon,
                        item["confidence"],
                        contact,
                        position,
                        distance,
                        width,
                        int(mask.sum()),
                        size,
                    )
                )
    return tracks, dict(rejected)
