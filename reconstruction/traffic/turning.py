"""Estimate a shared vehicle heading and trajectory from concurrent image silhouettes."""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares


def yaw_rotation(angle):
    cosine, sine = np.cos(angle), np.sin(angle)
    return np.array([[cosine, 0, sine], [0, 1, 0], [-sine, 0, cosine]])


@dataclass
class Outline:
    lens: object
    rotation: np.ndarray
    eye: np.ndarray
    scale: np.ndarray
    axes: np.ndarray
    target: np.ndarray
    sample_index: int
    weight: float


def outline_measurements(scene, observations, indices):
    angles = np.linspace(0, 2 * np.pi, 12, endpoint=False)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    views = []
    for s in observations:
        if s.time not in indices or s.area < 200:
            continue
        extremes = s.polygon[(np.einsum("ij,kj->ik", s.polygon, directions)).argmax(axis=0)]
        # Compare support lines which land inside the sensor. The unknown
        # extremity of a partially clipped vehicle would bias width and heading.
        inside = ((extremes > 4) & (extremes < np.array(s.size) - 4)).all(axis=1)
        if sum(inside) < 4:
            continue
        axes = directions[inside]
        target = np.max(np.einsum("ij,kj->ik", s.polygon, axes), axis=0)
        lens, rotation, eye = scene.camera_pose(s.camera, s.time)
        scale = np.asarray(s.size) / [lens.width, lens.height]
        views.append(
            Outline(
                lens,
                rotation,
                eye,
                scale,
                axes,
                target,
                indices[s.time],
                1 / max(15, np.sqrt(s.area)),
            )
        )
    return views


def outline_proxy(length, width, height):
    # A compact roof-and-body envelope used only to fit pose. Visible geometry
    # is subsequently recovered from the recorded masks with held-out checks.
    stations = [
        (-0.46, 0.04, 0.45),
        (-0.5, 0.32, 0.5),
        (-0.43, 0.61, 0.5),
        (-0.31, 0.95, 0.42),
        (0.07, 1.0, 0.41),
        (0.28, 0.62, 0.48),
        (0.48, 0.49, 0.48),
        (0.5, 0.22, 0.47),
        (0.45, 0.04, 0.43),
    ]
    return np.array(
        [(side * w * width, y * height, z * length) for z, y, w in stations for side in [-1, 1]]
    )


def fit_turning_pose(scene, samples, observations, normal, height):
    times = np.array([s["t"] for s in samples])
    if len({s.camera for s in observations}) < 2 or len(times) < 16 or np.max(np.diff(times)) > 0.5:
        return None
    reference = np.array([s["position"] for s in samples])
    shared = [s for s in samples if len(s["cameras"]) > 1]
    if len(shared) < 12:
        return None
    indices = {t: i for i, t in enumerate(times)}
    views = outline_measurements(scene, observations, indices)
    if len(views) < 24:
        return None
    knot_indices = np.unique(np.r_[np.arange(0, len(times), 4), len(times) - 1])
    knots = times[knot_indices]
    count = len(knots)
    path = reference[knot_indices][:, [0, 2]]
    gradient = np.gradient(path, knots, axis=0)
    heading = np.unwrap(np.arctan2(gradient[:, 0], gradient[:, 1]))
    initial = np.r_[[3.8, 1.6, 1.45], path.ravel(), heading]
    low = np.r_[[1.5, 0.65, 0.65], (path - 3 * height).ravel(), heading - 1.3]
    high = np.r_[[8, 3.4, 3.2], (path + 3 * height).ravel(), heading + 1.3]

    def decode(parameters):
        xy = parameters[3 : 3 + 2 * count].reshape(count, 2)
        coords = np.column_stack([np.interp(times, knots, column) for column in xy.T])
        yaw = np.interp(times, knots, parameters[-count:])
        centers = reference.copy()
        delta = coords - reference[:, [0, 2]]
        centers[:, 1] -= delta @ normal[[0, 2]] / normal[1]
        centers[:, [0, 2]] = coords
        return centers, yaw

    # Fit on three out of every four instants, preserving independent mask
    # views for the final shape-volume check.
    train = [v for v in views if v.sample_index % 4 != 2]
    if len(train) < 18:
        return None

    def residual(parameters):
        centers, yaw = decode(parameters)
        proxy = outline_proxy(*(parameters[:3] * height))
        cosine, sine = np.cos(yaw)[:, None], np.sin(yaw)[:, None]
        surface = np.broadcast_to(proxy, (len(yaw),) + proxy.shape).copy()
        surface[:, :, 0] = cosine * proxy[:, 0] + sine * proxy[:, 2]
        surface[:, :, 2] = -sine * proxy[:, 0] + cosine * proxy[:, 2]
        surface += centers[:, None, :]
        errors = []
        for v in train:
            xyz = np.einsum("ij,jk->ik", surface[v.sample_index] - v.eye, v.rotation)
            if np.any(xyz[:, 2] <= 0.02):
                # Wide-angle cameras can still observe an extremity at grazing incidence.
                xyz[:, 2] = np.maximum(xyz[:, 2], 0.02)
            projected = np.nan_to_num(
                v.lens.img_from_cam(xyz) * v.scale - 0.5, nan=1e4, posinf=1e4, neginf=-1e4
            )
            support = np.max(np.einsum("ij,kj->ik", projected, v.axes), axis=0)
            errors.extend(np.clip((support - v.target) * v.weight, -3, 3))
        # Prefer a smooth centerline and heading when the visible side cannot
        # distinguish adjacent poses. Temporal penalties use actual knot gaps.
        xy = parameters[3 : 3 + 2 * count].reshape(count, 2)
        errors.extend(
            (
                0.045 * np.diff(np.diff(xy, axis=0) / np.diff(knots)[:, None], axis=0) / height
            ).ravel()
        )
        errors.extend(0.11 * np.diff(np.diff(parameters[-count:]) / np.diff(knots)))
        return np.asarray(errors)

    result = least_squares(
        residual,
        initial,
        bounds=(low, high),
        max_nfev=65,
        loss="soft_l1",
        f_scale=0.055,
        ftol=0.001,
        xtol=0.001,
    )
    centers, yaws = decode(result.x)
    if np.max(np.abs(np.diff(yaws) / np.diff(times))) > 1.8:
        return None
    fitted = [
        {**sample, "position": center.tolist(), "yaw": float(angle)}
        for sample, center, angle in zip(samples, centers, yaws)
    ]
    quality = {
        "concurrent_timestamps": len(shared),
        "source_heading_change_degrees": float(np.degrees(np.ptp(yaws))),
        "proxy_dimensions_camera_heights": result.x[:3].tolist(),
        "median_normalized_support_error": float(np.median(np.abs(residual(result.x)))),
    }
    return fitted, quality
