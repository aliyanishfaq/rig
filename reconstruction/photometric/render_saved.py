"""Render the trained Rig PLY against additional held-out camera matrices."""

import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .model import seed_parameters
    from .render import camera_tensors, render_holdouts
else:
    from model import seed_parameters
    from render import camera_tensors, render_holdouts


def load_scene(path, device):
    with path.open("rb") as stream:
        lines = []
        for _ in range(60):
            row = stream.readline(256).decode("ascii").strip()
            if row == "end_header":
                break
            lines.append(row)
        else:
            raise ValueError("Invalid or incomplete trained Gaussian PLY header")
        if lines[:2] != ["ply", "format binary_little_endian 1.0"]:
            raise ValueError("Expected a little-endian trained Rig PLY")
        count = int(
            next(row.split()[-1] for row in lines if row.startswith("element vertex "))
        )
        columns = [
            row.split()[-1] for row in lines if row.startswith("property float ")
        ]
        data = np.fromfile(stream, dtype="<f4")
    if (
        count <= 0
        or len(columns) != len(set(columns))
        or data.size != count * len(columns)
    ):
        raise ValueError("Trained PLY records do not match their header")
    data = data.reshape(count, len(columns))
    if not np.isfinite(data).all():
        raise ValueError("Trained PLY contains non-finite coefficients")

    def fetch(names):
        # Explicit contiguity also decouples the device copy from the interleaved PLY storage.
        values = np.ascontiguousarray(data[:, [columns.index(name) for name in names]])
        return torch.from_numpy(values).to(device)

    return {
        "means": fetch(["x", "y", "z"]),
        "quats": fetch([f"rot_{i}" for i in range(4)]),
        "scales": fetch([f"scale_{i}" for i in range(3)]),
        "opacities": fetch(["opacity"])[:, 0],
        "sh0": fetch([f"f_dc_{i}" for i in range(3)])[:, None, :],
        "sh1": fetch([f"f_rest_{i}" for i in range(9)])
        .reshape(count, 3, 3)
        .transpose(1, 2)
        .contiguous(),
    }


def run(cameras, ply, output, seed=None):
    rows = json.loads(cameras.read_text())["views"]
    if not rows or any(
        row.get("split") != "holdout" or row.get("image") or row.get("mask")
        for row in rows
    ):
        raise ValueError(
            "Additional evaluation accepts only held-out poses without imagery"
        )
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids) or any(
        not key or Path(key).name != key for key in ids
    ):
        raise ValueError("Every held-out pose must have a distinct filename-safe ID")
    device = torch.device("cuda")
    field = load_scene(ply, device)
    views = camera_tensors(rows, device)
    output.mkdir(parents=True, exist_ok=False)
    render_holdouts(field, views, 1, output / "renders", output / "alpha")
    if seed is not None:
        baseline = seed_parameters(seed, device)
        render_holdouts(
            baseline, views, 0, output / "baseline", output / "baseline-alpha"
        )
    print(
        f"Rendered {len(views)} additional poses from {len(field['means']):,} trained Gaussians",
        flush=True,
    )


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--cameras", type=Path, required=True)
    args.add_argument("--ply", type=Path, required=True)
    args.add_argument("--output", type=Path, required=True)
    args.add_argument(
        "--seed",
        type=Path,
        help="Also render the exact initialized field for these poses",
    )
    parsed = args.parse_args()
    run(parsed.cameras, parsed.ply, parsed.output, parsed.seed)
