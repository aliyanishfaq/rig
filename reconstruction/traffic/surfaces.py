"""Export a colored visible surface sampled inside a real vehicle silhouette."""

from pathlib import Path

import numpy as np
from PIL import Image
from world_points import linear_colors

from .observations import mask_region
from .scene import world_rays


def shape_score(observation, depth_fit):
    x1, _, x2, _ = observation.bbox
    complete_sides = x1 > 4 and x2 < observation.size[0] - 4
    return (
        observation.area**0.7
        * observation.confidence
        * (1 if complete_sides else 0.35)
        * (1.6 if depth_fit else 1)
    )


def make_surface(observation, scene, reference_depth):
    mask, low = mask_region(observation.polygon, observation.size)
    # Avoid long triangle edges in thin features. Only fill observed neighboring pixels.
    stride = max(1, int(np.ceil(np.sqrt(observation.area / 4500))))
    y_grid, x_grid = np.mgrid[0 : mask.shape[0] : stride, 0 : mask.shape[1] : stride]
    visible = mask[y_grid, x_grid]
    x, y = x_grid[visible] + low[0], y_grid[visible] + low[1]
    image = np.asarray(Image.open(observation.image).convert("RGB"))
    if image.shape[:2] != (observation.size[1], observation.size[0]):
        raise ValueError(f"Unexpected image size {observation.image}")
    pixels = np.column_stack((x, y))
    lens, rotation, center = scene.camera_pose(observation.camera, observation.time)
    rays = world_rays(lens, rotation, pixels, observation.size)
    z = np.full(len(pixels), observation.distance)
    representation = "observed image cutout"
    if reference_depth is not None:
        source, fit, shape = reference_depth
        relative = np.fromfile(source, dtype="<f4").reshape(shape)
        depth_xy = np.floor(
            (pixels + 0.5) * np.array([shape[1], shape[0]]) / observation.size
        ).astype(int)
        depth_xy = np.clip(depth_xy, 0, [shape[1] - 1, shape[0] - 1])
        inverse = relative[depth_xy[:, 1], depth_xy[:, 0]] * fit["slope"] + fit["intercept"]
        usable = inverse > 0
        if usable.mean() >= 0.9:
            predicted = 10 / np.maximum(inverse, 1e-6)
            near_contact = usable & (y >= np.quantile(y, 0.85))
            if near_contact.any():
                reference = np.median(predicted[near_contact])
                if 0.55 < reference / observation.distance < 1.75:
                    # Monocular relief is anchored to the observed road contact.
                    # Depth discontinuities at the silhouette edge are unstable.
                    z += np.clip(
                        predicted - reference, -0.5 * observation.width, 0.5 * observation.width
                    )
                    representation = "observed depth surface"
    xyz = center + rays * z[:, None] - observation.position
    points = np.column_stack((xyz, linear_colors(image[y, x]))).astype("<f4")
    indices = np.full(visible.shape, -1, dtype=np.int32)
    indices[visible] = np.arange(visible.sum())
    tl, tr, bl, br = indices[:-1, :-1], indices[:-1, 1:], indices[1:, :-1], indices[1:, 1:]
    triangles = np.concatenate(
        [
            np.stack((tl, bl, tr), axis=-1).reshape(-1, 3),
            np.stack((tr, bl, br), axis=-1).reshape(-1, 3),
        ]
    )
    triangles = triangles[(triangles >= 0).all(axis=1)].astype("<u4")
    if not np.isfinite(points).all():
        raise ValueError("Nonfinite shape vertex")
    return points, triangles, representation


def depth_sources(sequence, world_manifest, depth_manifest):
    sources = {}
    for frame in world_manifest["frames"]:
        for camera, fit in frame["depth_fits"].items():
            depth = next(
                item
                for item in depth_manifest["cameras"][camera]["frames"]
                if item["sample_id"] == frame["sample_id"]
            )
            sources[camera, frame["time_seconds"]] = (
                Path(sequence) / "depth-preview" / depth["depth"],
                fit,
                (depth["height"], depth["width"]),
            )
    return sources
