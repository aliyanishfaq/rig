"""Projection and local Jacobian for a moving rigid rig with asynchronous exposures."""

import numpy as np
from scipy.spatial.transform import Rotation


def rotate(rotations, vectors):
    return np.einsum("nij,nj->ni", rotations, vectors)


def distort(xyz, lens, fisheye):
    x, y = (xyz[:, :2] / xyz[:, 2:]).T
    radius2 = x * x + y * y
    k1, k2, k3, k4 = lens[:, 4:8].T
    scale = 1 + k1 * radius2 + k2 * radius2**2
    u = x * scale + 2 * k3 * x * y + k4 * (radius2 + 2 * x * x)
    v = y * scale + k3 * (radius2 + 2 * y * y) + 2 * k4 * x * y
    if np.any(fisheye):
        selected = fisheye
        radius = np.sqrt(radius2[selected])
        theta = np.arctan(radius)
        t2 = theta**2
        coeffs = lens[selected, 4:8]
        expansion = np.sum(coeffs * np.column_stack((t2, t2**2, t2**3, t2**4)), axis=1)
        factor = theta / np.maximum(radius, 1e-12) * (1 + expansion)
        u[selected] = x[selected] * factor
        v[selected] = y[selected] * factor
    return np.column_stack((u * lens[:, 0] + lens[:, 2], v * lens[:, 1] + lens[:, 3]))


def image_velocity(ego_poses, seconds):
    rotations = Rotation.from_rotvec(ego_poses[:, :3]).as_matrix()
    centers = -rotate(rotations.transpose(0, 2, 1), ego_poses[:, 3:6])
    linear = np.gradient(centers, seconds, axis=0)
    omega = np.empty_like(centers)
    for i in range(len(seconds)):
        left, right = max(0, i - 1), min(len(seconds) - 1, i + 1)
        omega[i] = Rotation.from_matrix(
            rotations[right] @ rotations[left].T
        ).as_rotvec() / (seconds[right] - seconds[left])
    return omega, -rotate(rotations, linear)


def project(
    actor,
    sensor,
    intrinsics,
    timing,
    xyz,
    camera_ids,
    time_ids,
    sample_offsets,
    normalized_rows,
    velocity,
    fisheye,
    require_positive_depth=False,
):
    rotation = Rotation.from_rotvec(actor[:, :3]).as_matrix()
    rig_point = rotate(rotation[time_ids], xyz) + actor[time_ids, 3:]
    dt = (
        sample_offsets + timing[camera_ids, 0] + timing[camera_ids, 1] * normalized_rows
    )
    omega, linear = velocity
    rig_point += dt[:, None] * (np.cross(omega[time_ids], rig_point) + linear[time_ids])
    camera_rotation = Rotation.from_rotvec(sensor[:, :3]).as_matrix()
    camera_point = (
        rotate(camera_rotation[camera_ids], rig_point) + sensor[camera_ids, 3:]
    )
    pixels = distort(camera_point, intrinsics[camera_ids], fisheye[camera_ids])
    if require_positive_depth:
        pixels[camera_point[:, 2] <= 0] = np.nan
    return pixels
