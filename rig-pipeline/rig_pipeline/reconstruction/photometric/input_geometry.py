"""Camera coordinates, calibrated rectification and triangulation from training tracks."""

from collections import defaultdict
from dataclasses import dataclass

import cv2
import numpy as np

CAMERAS = (
    "front",
    "left_pillar",
    "right_pillar",
    "left_repeater",
    "right_repeater",
    "back",
)


@dataclass
class InputView:
    info: dict
    image: object
    lens: object
    rgb: np.ndarray
    mask: np.ndarray
    labels: np.ndarray
    valid: np.ndarray
    native_map: np.ndarray
    K: np.ndarray
    pose: np.ndarray


def interior_sky(labels, valid):
    """Keep only sky pixels clear of the uncertain skyline and rectification border."""
    sky = cv2.erode(
        ((labels == 10) & valid).astype(np.uint8), np.ones((9, 9), np.uint8)
    )
    sky[~valid] = 0
    return sky


def world_transforms(reference, plane, metric_scale):
    """Return similarities SfM→metric and legacy display→metric around the first camera."""
    up = np.asarray(plane["normal"], dtype=float)
    up /= np.linalg.norm(up)
    forward = np.array([0.0, 0.0, -1.0])
    forward -= up * (forward @ up)
    forward /= np.linalg.norm(forward)
    left = np.cross(up, forward)
    display_to_metric = np.eye(4)
    display_to_metric[:3, :3] = np.stack([forward, left, up]) * metric_scale / 10
    display_to_metric[2, 3] = plane["offset"] * metric_scale / 10
    display_from_sfm = np.eye(4)
    display_from_sfm[:3] = np.diag([10, -10, -10]) @ reference.cam_from_world().matrix()
    return display_to_metric @ display_from_sfm, display_to_metric


def metric_pose(image, transform, scale):
    pose = np.eye(4)
    camera_to_sfm = image.cam_from_world().inverse().matrix()
    pose[:3, :3] = transform[:3, :3] @ camera_to_sfm[:, :3] / scale
    pose[:3, 3] = transform[:3, :3] @ camera_to_sfm[:, 3] + transform[:3, 3]
    if not np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-7):
        raise ValueError("Camera pose rotation is not orthonormal")
    return pose


def rectification(lens, width, height):
    fx, fy = lens.params[:2] * np.array([width / lens.width, height / lens.height])
    K = np.array([[fx, 0, width / 2], [0, fy, height / 2], [0, 0, 1.0]])
    y, x = np.indices((height, width))
    rays = np.stack(
        [(x + 0.5 - width / 2) / fx, (y + 0.5 - height / 2) / fy, np.ones_like(x)], -1
    )
    native = (
        lens.img_from_cam(rays.reshape(-1, 3)).reshape(height, width, 2) - 0.5
    ).astype("f4")
    valid = (
        (native[:, :, 0] >= 0)
        & (native[:, :, 0] < lens.width - 1)
        & (native[:, :, 1] >= 0)
        & (native[:, :, 1] < lens.height - 1)
    )
    return K, native, valid


def project(view, xyz):
    with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
        camera = (xyz - view.pose[:3, 3]) @ view.pose[:3, :3]
    if not np.isfinite(camera).all():
        raise ValueError("Nonfinite camera coordinates")
    with np.errstate(divide="ignore", invalid="ignore"):
        uv = (
            camera[:, :2] / camera[:, 2:3] * [view.K[0, 0], view.K[1, 1]]
            + view.K[:2, 2]
        )
    return uv, camera[:, 2]


def triangulate_training_tracks(train):
    tracks = defaultdict(list)
    for v, view in enumerate(train):
        observations = [p for p in view.image.points2D if p.has_point3D()]
        native_xy = np.array([p.xy for p in observations])
        if not len(native_xy):
            continue
        normalized = view.lens.cam_from_img(native_xy)
        uv = normalized * [view.K[0, 0], view.K[1, 1]] + view.K[:2, 2]
        finite = np.isfinite(uv).all(1)
        for i in np.flatnonzero(finite):
            x, y = np.floor(uv[i]).astype(int)
            if (
                0 <= x < view.rgb.shape[1]
                and 0 <= y < view.rgb.shape[0]
                and view.mask[y, x]
            ):
                tracks[observations[i].point3D_id].append((v, uv[i], view.rgb[y, x]))

    points, colors, errors = [], [], []
    anchors = defaultdict(list)
    for observations in tracks.values():
        if len(observations) < 2:
            continue
        centers = np.array([train[i].pose[:3, 3] for i, _, _ in observations])
        rays = []
        for i, uv, _ in observations:
            v = train[i]
            ray = (
                np.r_[(uv - v.K[:2, 2]) / [v.K[0, 0], v.K[1, 1]], 1.0]
                @ v.pose[:3, :3].T
            )
            rays.append(ray / np.linalg.norm(ray))
        rays = np.asarray(rays)
        if np.min(rays @ rays.T) > np.cos(np.deg2rad(0.5)):
            continue
        normal = np.eye(3)[None, :, :] - rays[:, :, None] * rays[:, None, :]
        xyz = np.linalg.solve(normal.sum(0), np.einsum("nij,nj->i", normal, centers))
        residuals = []
        for i, uv, _ in observations:
            reprojected, z = project(train[i], xyz[None])
            residuals.append(
                np.linalg.norm(uv - reprojected[0]) if z[0] > 0.3 else np.inf
            )
        if (
            np.median(residuals) > 2.5
            or max(residuals) > 6
            or not np.isfinite(xyz).all()
        ):
            continue
        points.append(xyz)
        colors.append(np.median([rgb for _, _, rgb in observations], axis=0))
        errors.extend(residuals)
        for i, uv, _ in observations:
            anchors[i].append((uv, xyz))
    if not points:
        raise ValueError("No static points triangulated from training observations")
    return np.asarray(points), np.asarray(colors, dtype="uint8"), anchors, errors
