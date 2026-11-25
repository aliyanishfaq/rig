"""Sample visible, measured paint colors onto the accepted silhouette hull."""

import numpy as np
from PIL import Image
from world_points import linear_colors


def paint_visible(vertices, normals, views):
    best = np.zeros(len(vertices))
    colors = np.full((len(vertices), 3), 45, dtype=np.uint8)
    for view in views:
        pixels, inside, depth = view.project(vertices)
        direction = view.eye - vertices
        direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-6)
        cosine = np.einsum("ij,ij->i", direction, normals)
        # Facing test plus a small z-buffer avoid painting the back through the front.
        width, height = view.sample.size
        bins = np.clip(pixels, 0, [width - 1, height - 1]) // 4
        stride = (width + 3) // 4
        cell = bins[:, 1] * stride + bins[:, 0]
        closest = np.full(stride * ((height + 3) // 4), np.inf)
        np.minimum.at(closest, cell[inside], depth[inside])
        visible = inside & (depth <= closest[cell] + 0.06 * view.sample.width)
        score = np.where(visible, np.maximum(cosine, 0) * view.sample.area**0.8, 0)
        improve = score > best
        if improve.any():
            image = np.asarray(Image.open(view.sample.image).convert("RGB"))
            x, y = pixels[improve].T
            colors[improve] = image[y, x]
            best[improve] = score[improve]
    return linear_colors(colors), float(np.mean(best == 0))


def subdivide(vertices, faces, normals):
    """Add shared color samples without changing a single triangle's surface."""
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [0, 2]]])
    unique, mapping = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True)
    midpoints = len(vertices) + mapping.reshape(3, -1)
    a, b, c = faces.T
    ab, bc, ac = midpoints
    refined = np.concatenate(
        [np.column_stack(tri) for tri in [(a, ab, ac), (ab, b, bc), (ac, bc, c), (ab, bc, ac)]]
    )
    normals_mid = normals[unique].mean(axis=1)
    normals_mid /= np.maximum(np.linalg.norm(normals_mid, axis=1, keepdims=True), 1e-6)
    return (
        np.vstack((vertices, vertices[unique].mean(axis=1))),
        refined,
        np.vstack((normals, normals_mid)),
    )
