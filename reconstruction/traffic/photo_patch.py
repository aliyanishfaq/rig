"""Project sharp source-photo patches onto facets observed by the moving cameras."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .carving import SilhouetteView


def matched_pixels(projected, depth, view):
    """Align projected outline edges to the measured instance before texture lookup."""
    width, height = view.sample.size
    positive = (depth > 0.05) & (np.abs(projected) < 3000).all(axis=1)
    if positive.mean() < 0.9:
        return None
    outline = cv2.convexHull(projected[positive].astype("int32"))
    silhouette = np.zeros((height, width), dtype="uint8")
    cv2.fillConvexPoly(silhouette, outline, 1)
    actual = np.zeros_like(silhouette)
    low = view.low
    actual[low[1] : low[1] + view.mask.shape[0], low[0] : low[0] + view.mask.shape[1]] = view.mask
    intersection = (silhouette & actual).sum()
    overlap = intersection / max((silhouette | actual).sum(), 1)
    if overlap < 0.36:
        return None
    # A single affine correction per photograph preserves wheel and window
    # proportions. Pixel eligibility still requires the actual measured mask.
    source_x, source_y, source_w, source_h = cv2.boundingRect(silhouette)
    target_x, target_y, target_w, target_h = cv2.boundingRect(actual)
    projected_low = np.array([source_x, source_y])
    target_low = np.array([target_x, target_y])
    dimensions = np.array([target_w - 1, target_h - 1])
    factor = dimensions / np.maximum(1, [source_w - 1, source_h - 1])
    source = target_low + (projected - projected_low) * factor
    sample_xy = np.rint(source).astype("int32")
    inside = (sample_xy >= 0).all(axis=1) & (sample_xy < [width, height]).all(axis=1) & positive
    inside[inside] = actual[sample_xy[inside, 1], sample_xy[inside, 0]] != 0
    return source, inside, float(overlap)


def score_view(view, vertices, faces, centers, normals):
    pixels, _, depth = view.project(vertices)
    mapped = matched_pixels(pixels, depth, view)
    if mapped is None:
        return None
    uv, inside, overlap = mapped
    projected, _, z = view.project(centers)
    ray = view.eye - centers
    distance = np.linalg.norm(ray, axis=1)
    dot = np.einsum("ij,ij->i", ray, normals) / np.maximum(distance, 1e-6)
    width, height = view.sample.size
    visible = (projected >= 0).all(axis=1) & (projected < [width, height]).all(axis=1) & (z > 0.03)
    cells = np.clip(projected, 0, [width - 1, height - 1]) // 3
    stride = (width + 2) // 3
    indices = cells[:, 1] * stride + cells[:, 0]
    closest = np.full(stride * ((height + 2) // 3), np.inf)
    np.minimum.at(closest, indices[visible], z[visible])
    visible &= (
        (z < closest[indices] + 0.07 * view.sample.width) & (dot > 0.17) & inside[faces].all(axis=1)
    )
    # Favor a single high-resolution, well-aligned broadside photo across a panel.
    floor = np.quantile(vertices[:, 1], 0.03)
    roof = np.quantile(vertices[:, 1], 0.98) - floor
    visible &= ~((centers[:, 1] < floor + 0.23 * roof) & (normals[:, 1] < -0.4))
    quality = np.where(
        visible, overlap**2 * np.maximum(dot, 0) ** 3.2 / np.maximum(distance, 1.5) ** 0.7, 0
    )
    return view, uv, quality, overlap


def choose_photos(candidates, areas):
    available = list(candidates)
    chosen = []
    covered = np.zeros_like(areas)
    while available and len(chosen) < 5:
        gains = [np.sum(areas * np.maximum(c[2] - covered, 0)) for c in available]
        index = int(np.argmax(gains))
        if chosen and gains[index] < 0.014 * np.sum(areas * covered):
            break
        option = available.pop(index)
        chosen.append(option)
        # Similar viewing directions produce two wheels on one panel when poses
        # disagree by a few pixels. One photograph owns each angular sector.
        available = [
            c for c in available if c[0].direction @ option[0].direction < np.cos(np.deg2rad(32))
        ]
        covered = np.maximum(covered, option[2])
    return chosen


def coherent_labels(qualities, faces):
    # Adjacent coplanar faces should share the same high-resolution photograph.
    # Smoothing never makes a geometrically invisible face eligible for a source.
    best = qualities.max(axis=0)
    quality = qualities / np.maximum(best, 1e-9)
    labels = quality.argmax(axis=0)
    pairs = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [0, 2]]])
    owners = np.tile(np.arange(len(faces)), 3)
    edges = np.sort(pairs, axis=1)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    join = (edges[order[:-1]] == edges[order[1:]]).all(axis=1)
    left, right = owners[order[:-1]][join], owners[order[1:]][join]
    for _ in range(5):
        votes = np.zeros_like(quality)
        np.add.at(votes, (labels[left], right), 1)
        np.add.at(votes, (labels[right], left), 1)
        labels = np.argmax(np.where(qualities > 0, quality + 0.19 * votes, -1.0), axis=0)
    labels[best <= 0] = -1
    return labels


def pack_atlas(views, used):
    patches = []
    for index in used:
        view = views[index][0]
        low = view.low
        hi = low + np.array(view.mask.shape[::-1])
        x0, y0 = np.maximum(low - 3, 0)
        x1, y1 = np.minimum(hi + 3, view.sample.size)
        with Image.open(view.sample.image) as image:
            patch = image.convert("RGB").crop((x0, y0, x1, y1))
        patches.append((index, patch, np.array([x0, y0])))
    # A single strip avoids overlap or page-dependent mip coordinates.
    atlas = Image.new(
        "RGB", (sum(p.width + 6 for _, p, _ in patches), max(p.height for _, p, _ in patches) + 6)
    )
    offsets = {}
    x = 3
    for index, patch, low in patches:
        atlas.paste(patch, (x, 3))
        offsets[index] = np.array([x, 3]) - low
        x += patch.width + 6
    return atlas, offsets


def make_photo_patch(points, faces, observations, samples, scene, directory, identifier):
    states = {s["t"]: s for s in samples}
    vertices = points[:, :3]
    centers = vertices[faces].mean(axis=1)
    abc = vertices[faces]
    crosses = np.cross(abc[:, 1] - abc[:, 0], abc[:, 2] - abc[:, 0])
    # Marching-cubes triangle winding points into high-valued occupancy.
    crosses *= np.sign(np.sum((centers - vertices.mean(axis=0)) * crosses))
    areas = np.linalg.norm(crosses, axis=1)
    normals = crosses / np.maximum(areas[:, None], 1e-7)
    candidates = []
    for sample in observations:
        state = states.get(sample.time)
        if (
            state is None
            or sample.area < 900
            or sample.bbox[0] < 3
            or sample.bbox[2] > sample.size[0] - 3
        ):
            continue
        # Limit redundant near-identical frames during bake.
        if round(sample.time * 8) % 2 or sample.time in {0.0, samples[-1]["t"]}:
            continue
        view = SilhouetteView(sample, np.asarray(state["position"]), scene, state.get("yaw", 0))
        evaluation = score_view(view, vertices, faces, centers, normals)
        if evaluation and np.sum(evaluation[2] > 0) > 50:
            candidates.append(evaluation)
    if not candidates:
        return None
    views = choose_photos(candidates, areas)
    quality = np.stack([v[2] for v in views])
    # Keep the broadside photograph continuous across the doors and wheel arches.
    # A second source contributes only where its projection is clearly better.
    quality[0] *= 2.0
    labels = coherent_labels(quality, faces)
    used = list(np.unique(labels[labels >= 0]))
    if not used:
        return None
    atlas, offsets = pack_atlas(views, used)
    all_vertices = []
    all_faces = []
    n = 0
    photos = []
    for index in used:
        view, uv, _, iou = views[index]
        faces_here = faces[labels == index]
        unique, local = np.unique(faces_here, return_inverse=True)
        coords = (uv[unique] + offsets[index] + 0.5) / atlas.size
        coords[:, 1] = 1 - coords[:, 1]
        all_vertices.append(np.column_stack((vertices[unique], coords)).astype("<f4"))
        all_faces.append((local.reshape(-1, 3) + n).astype("<u4"))
        n += len(unique)
        photos.append(
            {
                "camera": view.sample.camera,
                "time_seconds": view.sample.time,
                "triangles": len(faces_here),
                "source_outline_overlap": iou,
            }
        )
    buffer = BytesIO()
    atlas.save(buffer, format="JPEG", quality=95, subsampling=0)
    blobs = {
        "vertices": ("bin", np.vstack(all_vertices).tobytes()),
        "indices": ("bin", np.vstack(all_faces).tobytes()),
        "texture": ("jpg", buffer.getvalue()),
    }
    result = {}
    for key, (ext, blob) in blobs.items():
        name = f"{identifier}-photo-{key}-{sha256(blob).hexdigest()[:12]}.{ext}"
        (Path(directory) / name).write_bytes(blob)
        result[key] = "tracks/shapes/" + name
    result["surface_area_fraction"] = float(areas[labels >= 0].sum() / areas.sum())
    result["sources"] = photos
    primary = views[0][0]
    result["preferred_view"] = {
        "direction": primary.direction.tolist(),
        "t": primary.sample.time,
        "camera": primary.sample.camera,
    }
    return result
