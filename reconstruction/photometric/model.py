"""First-party static scene parameters for calibrated multi-camera RGB supervision."""

from pathlib import Path

import numpy as np
import torch
from scipy.spatial import cKDTree

SH_DC = 0.28209479177387814


def seed_parameters(path: Path, device: torch.device, sparse_only=False):
    with np.load(path, allow_pickle=False) as seed:
        xyz = np.asarray(seed["xyz"], dtype=np.float32)
        rgb = seed["rgb"]
        kinds = seed["kind"] if "kind" in seed else np.zeros(len(xyz), dtype=np.uint8)
        if kinds.shape != (len(xyz),):
            raise ValueError("Every scene seed must have one kind")
        keep = kinds == 0 if sparse_only else np.ones(len(xyz), dtype=bool)
        xyz, rgb, kinds = xyz[keep], rgb[keep], kinds[keep]
        if xyz.ndim != 2 or xyz.shape[1] != 3 or len(xyz) < 4 or rgb.shape != xyz.shape:
            raise ValueError("Need at least four XYZ seeds with corresponding RGB")
        rgb = (
            rgb.astype(np.float32) / 255
            if rgb.dtype == np.uint8
            else rgb.astype(np.float32)
        )
        if (
            not np.isfinite(xyz).all()
            or not np.isfinite(rgb).all()
            or rgb.min() < 0
            or rgb.max() > 1
        ):
            raise ValueError("Seeds must contain finite metric XYZ and sRGB")
        if "scales" in seed:
            scales = np.array(seed["scales"][keep], dtype=np.float32)
        else:
            # Nearest-neighbor spacing covers observed surfaces without expanding isolated landmarks unboundedly.
            distances, _ = cKDTree(xyz).query(xyz, k=4, workers=-1)
            radius = np.sqrt(np.mean(np.square(distances[:, 1:]), axis=1)).clip(
                0.012, 0.85
            )
            scales = np.repeat(radius[:, None], 3, axis=1).astype(np.float32)
            # Kind 1 seeds came from multi-view verified road pixels on the fitted z-up road plane.
            road = kinds == 1
            scales[road, 2] = np.maximum(0.008, 0.18 * scales[road, 2])
        quats = np.zeros((len(xyz), 4), dtype=np.float32)
        quats[:, 0] = 1
        if "quats" in seed:
            quats = np.array(seed["quats"][keep], dtype=np.float32)
    if (
        scales.shape != xyz.shape
        or not np.isfinite(scales).all()
        or np.min(scales) <= 0
    ):
        raise ValueError("Seed scales must be positive finite XYZ axis extents")
    if (
        quats.shape != (len(xyz), 4)
        or not np.isfinite(quats).all()
        or np.min(np.linalg.norm(quats, axis=1)) < 1e-6
    ):
        raise ValueError("Seed rotations must be valid WXYZ quaternions")

    def make(array):
        return torch.nn.Parameter(
            torch.as_tensor(array, device=device, dtype=torch.float32)
        )

    return torch.nn.ParameterDict(
        {
            "means": make(xyz),
            "scales": make(np.log(scales)),
            "quats": make(quats),
            "opacities": make(np.full(len(xyz), -0.85, dtype=np.float32)),
            "sh0": make((rgb[:, None, :] - 0.5) / SH_DC),
            "sh1": make(np.zeros((len(xyz), 3, 3), dtype=np.float32)),
        }
    )


def optimizers_for(params, scene_extent):
    rates = {
        "means": 0.00018 * scene_extent,
        "scales": 0.006,
        "quats": 0.0015,
        "opacities": 0.045,
        "sh0": 0.014,
        "sh1": 0.0012,
    }
    return {
        name: torch.optim.Adam([value], lr=rates[name], eps=1e-8)
        for name, value in params.items()
    }


def rasterize(params, viewmat, intrinsics, width, height, degree):
    from gsplat import rasterization

    # A fixed neutral color exposes unobserved space identically in baseline and trained renders.
    foreground, alpha, info = rasterization(
        means=params["means"],
        quats=params["quats"],
        scales=params["scales"].exp(),
        opacities=params["opacities"].sigmoid(),
        colors=torch.cat((params["sh0"], params["sh1"]), dim=1)
        if degree
        else params["sh0"],
        sh_degree=degree,
        viewmats=viewmat[None],
        Ks=intrinsics[None],
        width=width,
        height=height,
        near_plane=0.12,
        far_plane=600,
        packed=True,
        rasterize_mode="classic",
    )
    neutral = viewmat.new_tensor([0.13, 0.15, 0.18])
    return foreground + (1 - alpha) * neutral, alpha, info


@torch.no_grad()
def write_ply(path, params):
    """Export the trained parameters using the 3DGS SH, log-scale and logit conventions."""

    def array(name):
        return params[name].detach().cpu().numpy()

    means = array("means")
    rotations = array("quats")
    rotations /= np.linalg.norm(rotations, axis=1, keepdims=True).clip(min=1e-8)
    higher = array("sh1").transpose(0, 2, 1).reshape(len(means), 9)
    data = np.column_stack(
        [
            means,
            array("sh0")[:, 0],
            higher,
            array("opacities"),
            array("scales"),
            rotations,
        ]
    ).astype("<f4")
    if not np.isfinite(data).all():
        raise ValueError("Trained scene contains non-finite Gaussian parameters")
    columns = [
        "x",
        "y",
        "z",
        *(f"f_dc_{i}" for i in range(3)),
        *(f"f_rest_{i}" for i in range(9)),
        "opacity",
        *(f"scale_{i}" for i in range(3)),
        *(f"rot_{i}" for i in range(4)),
    ]
    header = [
        "ply",
        "format binary_little_endian 1.0",
        f"element vertex {len(means)}",
        *(f"property float {name}" for name in columns),
        "end_header",
        "",
    ]
    with path.open("xb") as stream:
        stream.write("\n".join(header).encode("ascii"))
        data.tofile(stream)
