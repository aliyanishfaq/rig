"""Recover an approximate visible vehicle volume from overlapping real silhouettes."""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter, label
from skimage.measure import marching_cubes

from .observations import mask_region
from .paint import paint_visible, subdivide
from .turning import yaw_rotation


class SilhouetteView:
    def __init__(self, sample, center, scene, yaw=0):
        self.sample = sample
        self.lens, self.rotation, eye = scene.camera_pose(sample.camera, sample.time)
        canonical = yaw_rotation(yaw).T
        self.rotation = canonical @ self.rotation
        self.eye = canonical @ (eye - center)
        self.direction = self.eye / np.linalg.norm(self.eye)
        self.mask, self.low = mask_region(sample.polygon, sample.size)
        self.scale = np.asarray(sample.size) / [self.lens.width, self.lens.height]

    def project(self, vertices):
        xyz = np.einsum("ji,nj->ni", self.rotation, vertices - self.eye)
        uv = self.lens.img_from_cam(xyz) * self.scale - 0.5
        visible = np.isfinite(uv).all(axis=1) & (xyz[:, 2] > 0.01)
        pixels = np.zeros(uv.shape, dtype=np.int32)
        pixels[visible] = np.clip(np.rint(uv[visible]), -1e6, 1e6).astype(np.int32)
        local = pixels - self.low
        inside = visible & (local >= 0).all(axis=1) & (local < self.mask.shape[::-1]).all(axis=1)
        inside[inside] = self.mask[local[inside, 1], local[inside, 0]]
        return pixels, inside, xyz[:, 2]

    def silhouette_iou(self, vertices, faces):
        # Rasterize in a padded crop so projected geometry outside the mask is counted.
        pixels, _, depth = self.project(vertices)
        size = np.array(self.mask.shape[::-1])
        margin = np.maximum(4, size // 2)
        rendered = np.zeros(tuple((size + 2 * margin)[::-1]), dtype=np.uint8)
        vertices_2d = pixels - self.low + margin
        for triangle in vertices_2d[faces[(depth[faces] > 0.01).all(axis=1)]]:
            cv2.fillConvexPoly(rendered, triangle, 1)
        target = np.zeros_like(rendered)
        x, y = margin
        target[y : y + self.mask.shape[0], x : x + self.mask.shape[1]] = self.mask
        return np.sum(rendered & target) / max(np.sum(rendered | target), 1)


def choose_views(candidates, max_views=10):
    views = [max(candidates, key=lambda view: view.sample.area)]
    similarities = np.ones(len(candidates))
    while len(views) < max_views:
        for i, view in enumerate(candidates):
            similarities[i] = min(similarities[i], 1 - float(view.direction @ views[-1].direction))
        index = int(np.argmax(similarities))
        if similarities[index] < 1 - np.cos(np.deg2rad(2)):
            break
        views.append(candidates[index])
    return views


def carve_surface(observations, samples, scene, height, dimensions=None):
    states = {
        sample["t"]: (np.array(sample["position"]), sample.get("yaw", 0)) for sample in samples
    }
    candidates = [
        SilhouetteView(s, states[s.time][0], scene, states[s.time][1])
        for s in observations
        if s.time in states and s.area >= 200 and s.bbox[0] > 4 and s.bbox[2] < s.size[0] - 4
    ]
    if len(candidates) < 15:
        return None
    hold_times = {s["t"] for i, s in enumerate(samples) if i % 4 == 2}
    train = [v for v in candidates if v.sample.time not in hold_times]
    held = [v for v in candidates if v.sample.time in hold_times]
    if not train or not held:
        return None
    training = choose_views(train)
    if len(training) < 3:
        return None
    spread = np.degrees(
        np.arccos(
            np.clip(
                min(
                    first.direction @ second.direction for first in training for second in training
                ),
                -1,
                1,
            )
        )
    )
    if spread < 18:
        return None
    held = [held[i] for i in np.linspace(0, len(held) - 1, min(len(held), 6)).astype(int)]
    width = float(np.median([v.sample.width for v in training]))
    if not 0.35 * height < width < 8 * height:
        return None
    dy = np.clip(width * 0.65, 0.65 * height, 2.9 * height)
    spacing = max(width / 40, dy / 36)
    lateral = np.arange(-width * 1.1, width * 1.1, spacing)
    vertical = np.arange(-dy * 0.2, dy * 1.6, spacing)
    coordinates = np.stack(np.meshgrid(lateral, vertical, lateral, indexing="ij"), axis=-1)
    if dimensions is not None:
        # A single-sided visual hull can extend along every viewing ray. Limit the
        # unseen volume using the footprint fit from two views of the moving car.
        length, body_width, roof = np.asarray(dimensions) * height
        spacing = min(body_width / 28, roof / 26)
        x = np.arange(-body_width * 0.65, body_width * 0.65 + spacing, spacing)
        y = np.arange(-roof * 0.05, roof * 1.22 + spacing, spacing)
        z = np.arange(-length * 0.67, length * 0.67 + spacing, spacing)
        coordinates = np.stack(np.meshgrid(x, y, z, indexing="ij"), axis=-1)
    local = coordinates.reshape(-1, 3)
    support = (
        np.stack([view.project(local)[1] for view in training])
        .mean(axis=0)
        .reshape(coordinates.shape[:3])
    )
    support = gaussian_filter(support, 0.65)
    keep = support >= 0.66
    for axis in range(3):
        keep.swapaxes(axis, 0)[[0, -1]] = False
    components, num = label(keep)
    if not num:
        return None
    counts = np.bincount(components.ravel())
    counts[0] = 0
    if counts.max() < 75:
        return None
    keep = components == np.argmax(counts)
    verts, faces, normals, _ = marching_cubes(
        gaussian_filter(keep.astype(np.float32), 1), level=0.5, spacing=(spacing,) * 3
    )
    verts = verts + coordinates[0, 0, 0]
    scores = [v.silhouette_iou(verts, faces) for v in held]
    if np.median(scores) < 0.55 or np.quantile(scores, 0.2) < 0.35:
        return None
    verts, faces, normals = subdivide(verts, faces, normals)
    colors, unknown = paint_visible(verts, normals, training)
    if unknown > 0.75:
        return None
    quality = {
        "input_views": len(training),
        "view_angle_spread_degrees": float(spread),
        "held_masks": len(scores),
        "median_held_silhouette_iou": float(np.median(scores)),
        "unobserved_color_vertex_fraction": unknown,
    }
    return np.column_stack((verts, colors)).astype("<f4"), faces.astype("<u4"), quality
