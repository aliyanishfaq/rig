"""Reproject observed road pixels onto the local road plane estimated from landmarks."""

from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def road_patch(scene, road, output):
    normal = np.array(road["normal"])
    height = road["camera_height"]
    centers = scene.poses["front"][-1]
    step = height / 20
    axes = [
        np.arange(
            centers[:, axis].min() - height * 18,
            centers[:, axis].max() + height * 18,
            step,
        )
        for axis in (0, 2)
    ]
    x, z = np.meshgrid(*axes)
    y = -(normal[0] * x + normal[2] * z + road["offset"]) / normal[1]
    points = np.stack((x, y, z), axis=-1).reshape(-1, 3)
    color = np.zeros((len(points), 3), dtype=np.uint8)
    best = np.full(len(points), np.inf)
    for view in sorted(scene.model.images.values(), key=lambda image: image.name):
        camera, stem = Path(view.name).parts
        lens, rotation, center = scene.camera_pose(
            camera, (int(Path(stem).stem) - 18) / 2
        )
        # Short rays constrain errors from grade changes and grazing angles.
        nearby = np.flatnonzero(
            np.square(points[:, 0] - center[0]) + np.square(points[:, 2] - center[2])
            < (15 * height) ** 2
        )
        rays = np.einsum("ij,jk->ik", points[nearby] - center, rotation)
        forward = rays[:, 2] > 0.2 * height
        nearby, rays = nearby[forward], rays[forward]
        if not len(nearby):
            continue
        uv = lens.img_from_cam(rays)
        visible = (
            np.isfinite(uv).all(axis=1)
            & (uv[:, 0] > 0.04 * lens.width)
            & (uv[:, 0] < 0.96 * lens.width)
            & (uv[:, 1] > 0.08 * lens.height)
            & (uv[:, 1] < 0.85 * lens.height)
        )
        uv, nearby, rays = uv[visible], nearby[visible], rays[visible]
        labels = np.array(
            Image.open(scene.sequence / "world-semantics/labels" / (view.name + ".png"))
        )
        road_mask = cv2.erode((labels == 0).astype("uint8"), np.ones((13, 13), "uint8"))
        xx, yy = np.floor(uv).astype(int).T
        # Prefer cameras closest to each road pixel to retain texture resolution.
        distance = np.linalg.norm(rays, axis=1)
        keep = (road_mask[yy, xx] > 0) & (distance < best[nearby])
        idx = nearby[keep]
        if len(idx):
            rgb = np.array(
                Image.open(scene.sequence / "images" / view.name).convert("RGB")
            )
            color[idx] = rgb[yy[keep], xx[keep]]
            best[idx] = distance[keep]
    atlas = color.reshape((*x.shape, 3))
    Image.fromarray(atlas).save(output / "road.jpg", quality=93)
    rows, cols = x.shape
    stride = 4
    iy, ix = np.mgrid[0:rows:stride, 0:cols:stride]
    verts = np.column_stack(
        (
            x[iy, ix].ravel(),
            y[iy, ix].ravel(),
            z[iy, ix].ravel(),
            (ix.ravel() + 0.5) / cols,
            1 - (iy.ravel() + 0.5) / rows,
        )
    )
    available = np.isfinite(best).reshape((rows, cols)).astype("uint8")
    valid = cv2.erode(available, np.ones((2 * stride + 1, 2 * stride + 1), "uint8"))[
        iy, ix
    ]
    a = np.arange(iy.size).reshape(iy.shape)[:-1, :-1]
    corners = np.stack((a, a + 1, a + 1 + ix.shape[1], a + ix.shape[1]), axis=-1)
    quads = corners[valid.ravel()[corners].all(axis=-1)]
    indices = quads[:, [0, 1, 2, 0, 2, 3]].ravel().astype("<u4")
    verts.astype("<f4").tofile(output / "road-vertices.bin")
    indices.tofile(output / "road-indices.bin")
    return {
        "vertices": "road-vertices.bin",
        "indices": "road-indices.bin",
        "texture": "road.jpg",
        "triangles": len(indices) // 3,
        "source": "road-class pixels in calibrated views",
        "observed_texels": int(available.sum()),
        "plane_validation": road,
    }
