"""Save calibrated holdouts and unmeasured orbit views from the same trained Gaussian field."""

import json
import shutil
import subprocess

import numpy as np
import torch
from PIL import Image

if __package__:
    from .model import rasterize
else:
    from model import rasterize


def camera_tensors(rows, device):
    result = []
    for row in rows:
        c2w = np.array(row["c2w"], dtype=np.float32)
        K = np.array(row["K"], dtype=np.float32)
        if (
            c2w.shape != (4, 4)
            or K.shape != (3, 3)
            or not np.isfinite(c2w).all()
            or not np.isfinite(K).all()
        ):
            raise ValueError(f"Invalid camera matrix for {row['id']}")
        result.append(
            {
                **row,
                "viewmat": torch.from_numpy(np.linalg.inv(c2w)).to(device),
                "intrinsics": torch.from_numpy(K).to(device),
            }
        )
    return result


def render_view(params, view, degree):
    rgb, alpha, info = rasterize(
        params,
        view["viewmat"],
        view["intrinsics"],
        view["width"],
        view["height"],
        degree,
    )
    return rgb[0], alpha[0, ..., 0], info


def pixel_bytes(value):
    return (value.clamp(0, 1) * 255).round().to(torch.uint8).cpu().numpy()


@torch.no_grad()
def render_holdouts(params, views, degree, directory, alpha_dir=None):
    directory.mkdir()
    if alpha_dir:
        alpha_dir.mkdir()
    coverage = {}
    for view in views:
        rgb, alpha, _ = render_view(params, view, degree)
        if not torch.isfinite(rgb).all() or not torch.isfinite(alpha).all():
            raise ValueError(f"Nonfinite holdout render for {view['id']}")
        Image.fromarray(pixel_bytes(rgb)).save(directory / (view["id"] + ".png"))
        if alpha_dir:
            Image.fromarray(pixel_bytes(alpha)).save(alpha_dir / (view["id"] + ".png"))
        coverage[view["id"]] = float((alpha > 0.5).float().mean())
    return coverage


def orbit_views(views, angles=None, radius=11.5, height_offset=1.5):
    front = sorted(
        (v for v in views if v["camera"] == "front"), key=lambda v: v["time_seconds"]
    )
    if not front:
        raise ValueError("Need a front camera for a vehicle-relative orbit")
    middle = front[len(front) // 2]
    pose = np.asarray(middle["c2w"])
    up = np.array([0.0, 0.0, 1.0])
    forward = pose[:3, 2].copy()
    forward[2] = 0.0
    forward /= np.linalg.norm(forward)
    left = np.cross(up, forward)
    center = pose[:3, 3] + forward * 8.0
    width, height = 960, 544
    focal = 0.5 * width / np.tan(np.radians(74 / 2))
    K = [[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1]]
    result = []
    if angles is None:
        angles = np.linspace(-27, 27, 73)
    for i, angle in enumerate(np.radians(angles)):
        position = (
            center
            - radius * (np.cos(angle) * forward + np.sin(angle) * left)
            + height_offset * up
        )
        z = center - position
        z /= np.linalg.norm(z)
        x = np.cross(z, up)
        x /= np.linalg.norm(x)
        transform = np.eye(4)
        transform[:3, :3] = np.column_stack((x, np.cross(z, x), z))
        transform[:3, 3] = position
        result.append(
            {
                "id": f"orbit-{i:03d}",
                "width": width,
                "height": height,
                "K": K,
                "c2w": transform.tolist(),
            }
        )
    return result


@torch.no_grad()
def export_orbit(params, views, degree, destination):
    directory = destination / "orbit"
    directory.mkdir()
    alpha_dir = destination / "orbit-alpha"
    alpha_dir.mkdir()
    poses = orbit_views(views)
    (directory / "cameras.json").write_text(json.dumps(poses, separators=(",", ":")))
    device = params["means"].device
    for i, view in enumerate(camera_tensors(poses, device)):
        rgb, alpha, _ = render_view(params, view, degree)
        Image.fromarray(pixel_bytes(alpha)).save(
            alpha_dir / f"{i:03d}.png", compress_level=2
        )
        photo = Image.fromarray(pixel_bytes(rgb))
        photo.save(directory / f"{i:03d}.jpg", quality=93)
        if i in (0, len(poses) // 2, len(poses) - 1):
            photo.save(directory / f"{i:03d}.png")
    stress = orbit_views(views, angles=[55.0], radius=15.0, height_offset=5.0)
    (directory / "stress-camera.json").write_text(
        json.dumps(stress[0], separators=(",", ":"))
    )
    rgb, alpha, _ = render_view(params, camera_tensors(stress, device)[0], degree)
    Image.fromarray(pixel_bytes(alpha)).save(alpha_dir / "stress.png")
    Image.fromarray(pixel_bytes(rgb)).save(directory / "stress.png")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-framerate",
                "18",
                "-i",
                str(directory / "%03d.jpg"),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(destination / "orbit.mp4"),
            ],
            check=True,
        )
