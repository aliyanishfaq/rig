"""Camera trajectories and a local road plane in the viewer's world coordinates."""

import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pycolmap
from PIL import Image
from scipy.spatial.transform import Rotation, Slerp


class Scene:
    def __init__(self, sequence, calibration):
        self.sequence = Path(sequence)
        self.model = pycolmap.Reconstruction(calibration)
        images = sorted(self.model.images.values(), key=lambda image: image.name)
        reference = next(image for image in images if image.name.startswith("front/"))
        self.world_to_display = np.diag([1, -1, -1]) @ reference.cam_from_world().rotation.matrix()
        self.origin = reference.projection_center()
        views = defaultdict(list)
        for image in images:
            views[image.name.partition("/")[0]].append(image)
        self.poses = {}
        manifest = json.loads((self.sequence / "sequence.json").read_text())
        clock = {
            camera: {int(s["sample_id"]): s["time_seconds"] for s in view["samples"]}
            for camera, view in manifest["cameras"].items()
        }
        origin_seconds = clock["front"][int(Path(reference.name).stem)]
        for camera, observations in views.items():
            times = np.array(
                [clock[camera][int(Path(view.name).stem)] - origin_seconds for view in observations]
            )
            rotations = [
                self.world_to_display @ view.cam_from_world().inverse().rotation.matrix()
                for view in observations
            ]
            centers = np.array([self.to_display(view.projection_center()) for view in observations])
            self.poses[camera] = (
                self.model.cameras[observations[0].camera_id],
                times,
                Slerp(times, Rotation.from_matrix(rotations)),
                centers,
            )

    def to_display(self, xyz):
        return np.einsum("ij,...j->...i", self.world_to_display, xyz - self.origin) * 10

    def camera_pose(self, camera, time):
        lens, times, spline, centers = self.poses[camera]
        rotation = spline(time).as_matrix()
        center = np.array([np.interp(time, times, col) for col in centers.T])
        return lens, rotation, center

    def road_landmarks(self):
        road_votes, votes = Counter(), Counter()
        for image in self.model.images.values():
            label_path = self.sequence / "world-semantics/labels" / (image.name + ".png")
            labels = np.asarray(Image.open(label_path))
            for measurement in image.points2D:
                if not measurement.has_point3D():
                    continue
                x, y = (measurement.xy - 0.5).round().astype(int)
                if not (0 <= x < labels.shape[1] and 0 <= y < labels.shape[0]):
                    continue
                votes[measurement.point3D_id] += 1
                if labels[y, x] == 0:  # Cityscapes road
                    road_votes[measurement.point3D_id] += 1
        accepted = [
            self.model.points3D[key].xyz
            for key, n in road_votes.items()
            if n >= 2 and n >= 0.75 * votes[key]
        ]
        return self.to_display(np.asarray(accepted))


def fit_road(points, centers):
    if len(points) < 100:
        raise ValueError(f"Insufficient road landmarks ({len(points)})")
    # Threshold is relative to camera height. Arbitrary SfM scale cancels here.
    height = float(np.median(centers[:, 1]) - np.median(points[:, 1]))
    if height <= 0:
        raise ValueError("Road estimate is above the camera")
    training, held = points[np.arange(len(points)) % 5 != 0], points[::5]
    rng = np.random.default_rng(174)
    best = np.zeros(len(training), dtype=bool)
    for _ in range(300):
        a, b, c = training[rng.choice(len(training), 3, replace=False)]
        normal = np.cross(b - a, c - a)
        norm = np.linalg.norm(normal)
        if norm < 1e-7 or abs(normal[1]) / norm < 0.85:
            continue
        inliers = np.abs(np.einsum("ij,j->i", training - a, normal / norm)) < height * 0.09
        if inliers.sum() > best.sum():
            best = inliers
    if best.mean() < 0.5:
        raise ValueError("No dominant road plane")
    center = np.mean(training[best], axis=0)
    normal = np.linalg.svd(training[best] - center, full_matrices=False)[2][-1]
    if normal[1] < 0:
        normal *= -1
    offset = -float(center @ normal)
    residual = np.abs(np.einsum("ij,j->i", held, normal) + offset)
    height = float(np.median(np.einsum("ij,j->i", centers, normal) + offset))
    diagnostics = {
        "normal": normal.tolist(),
        "offset": offset,
        "camera_height": height,
        "landmark_count": len(points),
        "held_count": len(held),
        "median_held_error_over_camera_height": float(np.median(residual) / height),
        "p90_held_error_over_camera_height": float(np.quantile(residual, 0.9) / height),
    }
    if diagnostics["median_held_error_over_camera_height"] > 0.1:
        raise ValueError(f"Road plane failed held-landmark check: {diagnostics}")
    return normal, offset, height, diagnostics


def world_rays(lens, rotation, pixels, image_size):
    lens_pixels = (np.asarray(pixels) + 0.5) * ([lens.width, lens.height] / np.asarray(image_size))
    uv = lens.cam_from_img(lens_pixels)
    return np.einsum("ij,nj->ni", rotation, np.column_stack((uv, np.ones(len(uv)))))
