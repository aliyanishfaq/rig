"""Depth-tested textured grid surfaces and a persistent multiframe background map."""

import cv2
import numpy as np

STEP = 4
UNTRACKED = 65534
INVALID = 65535
VOXEL = 0.18
MAP_VERTEX = np.dtype([("xyz", "<f4", (3,)), ("color", "u1", (4,))])


def pixel_grid(width, height):
    return np.meshgrid(np.arange(1, width, STEP), np.arange(1, height, STEP))


def observation_grid(depth, valid, objects, tracked):
    labels = np.zeros(depth.shape, np.uint16)
    for item in sorted(objects, key=lambda d: d["confidence"]):
        cv2.fillPoly(
            labels,
            [np.asarray(item["polygon"], np.int32)],
            tracked.get(item["track_id"], UNTRACKED),
        )
    x, y = pixel_grid(depth.shape[1], depth.shape[0])
    z = depth[y, x]
    ids = labels[y, x]
    ids[~valid[y, x] | (z < 0.95) | (~np.isfinite(z))] = INVALID
    return np.stack([np.rint(np.clip(z, 0, 120) * 100).astype(np.uint16), ids], axis=-1)


def vertices(grid, K, pose, width, height):
    u, v = pixel_grid(width, height)
    xy = np.stack((u + 0.5, v + 0.5, np.ones_like(u)), axis=-1)
    rays = xy @ np.linalg.inv(K).T
    xyz = rays * (grid[:, :, 0].astype(np.float32)[:, :, None] * 0.01)
    world = xyz @ pose[:3, :3].T + pose[:3, 3]
    uv = xy[:, :, :2] / np.array([width, height])
    return world.astype(np.float32), uv.astype(np.float32)


def triangles(grid):
    h, w = grid.shape[:2]
    corners = (np.arange(h - 1)[:, None] * w + np.arange(w - 1)[None, :]).reshape(-1)
    tri = np.concatenate(
        [
            np.column_stack((corners, corners + w, corners + 1)),
            np.column_stack((corners + 1, corners + w, corners + w + 1)),
        ]
    ).astype(np.uint32)
    z = grid[:, :, 0].reshape(-1)[tri].astype(float) * 0.01
    ids = grid[:, :, 1].reshape(-1)[tri]
    keep = (
        (ids[:, 0] != INVALID)
        & (ids[:, 0] == ids[:, 1])
        & (ids[:, 0] == ids[:, 2])
        & (z.max(axis=1) - z.min(axis=1) < 0.18 * z.min(axis=1) + 0.18)
    )
    return tri[keep], ids[keep, 0]


def fuse_background(xyz, colors, times, output):
    xyz = np.concatenate(xyz)
    colors = np.concatenate(colors)
    times = np.concatenate(times)
    voxels = np.floor(xyz / VOXEL).astype(np.int32)
    _, indices = np.unique(voxels, axis=0, return_inverse=True)
    counts = np.bincount(indices)
    first = np.full(len(counts), 65535, np.int32)
    last = np.zeros(len(counts), np.int32)
    np.minimum.at(first, indices, times)
    np.maximum.at(last, indices, times)
    supported = last > first
    if not supported.any():
        raise ValueError("No background voxels supported at distinct times")
    packed = np.zeros(int(supported.sum()), dtype=MAP_VERTEX)
    for i in range(3):
        packed["xyz"][:, i] = (np.bincount(indices, weights=xyz[:, i]) / counts)[
            supported
        ]
        packed["color"][:, i] = np.rint(
            (np.bincount(indices, weights=colors[:, i]) / counts)[supported]
        ).astype(np.uint8)
    packed["color"][:, 3] = 255
    packed.tofile(output)
    return len(packed)
