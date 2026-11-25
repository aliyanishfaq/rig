"""Render a learned moving vehicle and learned static world in one depth-sorted pass."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import torch
from gsplat import rasterization
from model import SH_DC
from PIL import Image
from render import pixel_bytes
from scipy.spatial.transform import Rotation, Slerp

NEUTRAL = [0.13, 0.15, 0.18]


def read_field(path, device):
    with path.open("rb") as source:
        header = []
        while len(header) < 100:
            line = source.readline().decode("ascii").strip()
            header.append(line)
            if line == "end_header":
                break
        if (
            header[:2] != ["ply", "format binary_little_endian 1.0"]
            or header[-1] != "end_header"
        ):
            raise ValueError(f"Unsupported Gaussian PLY {path}")
        names = [
            line.split()[-1] for line in header if line.startswith("property float ")
        ]
        count = int(
            next(
                line.split()[-1]
                for line in header
                if line.startswith("element vertex ")
            )
        )
        values = np.fromfile(source, dtype="<f4").reshape(count, len(names))

    def fields(keys):
        return torch.from_numpy(
            np.ascontiguousarray(values[:, [names.index(key) for key in keys]])
        ).to(device)

    return {
        "means": fields(["x", "y", "z"]),
        "quats": fields([f"rot_{i}" for i in range(4)]),
        "scales": fields([f"scale_{i}" for i in range(3)]).exp(),
        "opacity": fields(["opacity"])[:, 0].sigmoid(),
        "dc": fields([f"f_dc_{i}" for i in range(3)]),
        "sh1": fields([f"f_rest_{i}" for i in range(9)]).reshape(count, 3, 3),
    }


def colors(field, eye):
    # PLY stores first-order coefficients separately for each output color.
    dx, dy, dz = torch.nn.functional.normalize(field["means"] - eye, dim=1).unbind(-1)
    coeff = 0.4886025119029199 * torch.stack([-dy, dz, -dx], dim=1)
    return (
        0.5 + SH_DC * field["dc"] + torch.einsum("nck,nk->nc", field["sh1"], coeff)
    ).clamp_min(0)


def interpolate_poses(times, matrices, queries):
    matrices = np.stack(matrices)
    rotations = Slerp(times, Rotation.from_matrix(matrices[:, :3, :3]))(
        queries
    ).as_matrix()
    positions = np.stack(
        [np.interp(queries, times, col) for col in matrices[:, :3, 3].T], axis=-1
    )
    return rotations, positions


@torch.inference_mode()
def render(args):
    device = torch.device("cuda")
    field, actor = (read_field(path, device) for path in (args.scene, args.actor))
    actor_rows = json.loads(args.actor_cameras.read_text())["views"]
    actor_path = {row["time_seconds"]: row["world_from_actor"] for row in actor_rows}
    times = sorted(actor_path)
    scene_views = json.loads(args.scene_cameras.read_text())["views"]
    front = sorted(
        (row for row in scene_views if row["camera"] == "front"),
        key=lambda row: row["time_seconds"],
    )
    ego_times = np.array([row["time_seconds"] for row in front])
    ego_times -= ego_times[0]
    if len(times) < 2 or times[0] < ego_times[0] or times[-1] > ego_times[-1]:
        raise ValueError("Actor trajectory falls outside calibrated scene")
    query = np.linspace(times[0], times[-1], round((times[-1] - times[0]) * 16) + 1)
    body_R, body_xyz = interpolate_poses(times, [actor_path[t] for t in times], query)
    ego_R, ego_xyz = interpolate_poses(ego_times, [row["c2w"] for row in front], query)
    args.out.mkdir(parents=True, exist_ok=False)
    frame_dir = args.out / "frames"
    frame_dir.mkdir()
    width, height = 960, 544
    focal = width * 0.5 / np.tan(np.radians(70 / 2))
    K = torch.tensor(
        [[[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1]]],
        device=device,
        dtype=torch.float32,
    )
    fixed_actor_quats = Rotation.from_quat(
        actor["quats"].cpu().numpy()[:, [1, 2, 3, 0]]
    )
    to_tensor = lambda x: torch.tensor(x, device=device, dtype=torch.float32)
    scales = torch.cat([field["scales"], actor["scales"]])
    opacity = torch.cat([field["opacity"], actor["opacity"]])
    recorded = []
    for i, (R, center) in enumerate(zip(body_R, body_xyz)):
        eye = ego_xyz[i] - 0.7 * ego_R[i, :, 2] + np.array([0.0, 0.0, 0.65])
        target = center + np.array([0.0, 0.0, 0.85])
        z = target - eye
        z /= np.linalg.norm(z)
        x = np.cross(z, [0.0, 0.0, 1.0])
        x /= np.linalg.norm(x)
        pose = np.eye(4)
        pose[:3, :3] = np.column_stack([x, np.cross(z, x), z])
        pose[:3, 3] = eye
        recorded.append({"t": float(query[i]), "c2w": pose.tolist()})
        means = torch.cat(
            [field["means"], actor["means"] @ to_tensor(R.T) + to_tensor(center)]
        )
        actor_quats = (Rotation.from_matrix(R) * fixed_actor_quats).as_quat()[
            :, [3, 0, 1, 2]
        ]
        quats = torch.cat([field["quats"], to_tensor(actor_quats)])
        rgb = torch.cat(
            [
                colors(field, to_tensor(eye)),
                colors(actor, to_tensor(R.T @ (eye - center))),
            ]
        )
        pixels, alpha, _ = rasterization(
            means=means,
            quats=quats,
            scales=scales,
            opacities=opacity,
            colors=rgb,
            viewmats=to_tensor(np.linalg.inv(pose))[None],
            Ks=K,
            width=width,
            height=height,
            near_plane=0.12,
            far_plane=600,
            packed=True,
        )
        pixels = pixels + (1 - alpha) * to_tensor(NEUTRAL)
        Image.fromarray(pixel_bytes(pixels[0])).save(
            frame_dir / f"{i:03d}.jpg", quality=94
        )
    (args.out / "cameras.json").write_text(json.dumps(recorded))
    if shutil.which("ffmpeg"):
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-framerate",
                "16",
                "-i",
                str(frame_dir / "%03d.jpg"),
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libx264",
                "-movflags",
                "+faststart",
                str(args.out / "moving-suv.mp4"),
            ],
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("scene", "actor", "scene_cameras", "actor_cameras", "out"):
        parser.add_argument(arg, type=Path)
    render(parser.parse_args())
