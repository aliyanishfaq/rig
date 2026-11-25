"""Fit Gaussian appearance and small shape corrections to a tracked, masked moving actor."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch
from model import optimizers_for, seed_parameters, write_ply
from PIL import Image
from render import camera_tensors, pixel_bytes, render_view
from torch.nn import functional as F


def load_training(bundle, device):
    records = json.loads((bundle / "cameras.json").read_text())["views"]
    views = camera_tensors(records, device)
    train = [v for v in views if v["split"] == "train"]
    held = [v for v in views if v["split"] == "holdout"]
    for v in train:
        with Image.open(bundle / "images" / (v["id"] + ".png")) as photo:
            rgba = (
                torch.from_numpy(np.array(photo.convert("RGBA"))).to(device).float()
                / 255
            )
        v["rgb"], v["mask"] = rgba[..., :3], rgba[..., 3]
        unknown = (rgba[..., 3] == 0) & (rgba[..., 0] == 1) & (rgba[..., 2] == 1)
        v["valid"] = ~unknown
    return train, held


@torch.no_grad()
def save_views(params, views, directory, degree):
    directory.mkdir()
    for view in views:
        rgb, alpha, _ = render_view(params, view, degree)
        Image.fromarray(pixel_bytes(rgb)).save(directory / (view["id"] + ".png"))
        Image.fromarray(pixel_bytes(alpha)).save(
            directory / (view["id"] + "-alpha.png")
        )


def fit(args):
    device = torch.device("cuda")
    rng = np.random.default_rng(410)
    torch.manual_seed(410)
    train, held = load_training(args.bundle, device)
    if not train or not held:
        raise ValueError("Need training observations and held-out camera poses")
    params = seed_parameters(args.bundle / "seed.npz", device)
    centers = params["means"].detach().clone()
    optimizers = optimizers_for(params, 3.0)
    args.output.mkdir(parents=True, exist_ok=False)
    save_views(params, held, args.output / "baseline", 0)
    losses = []
    start = time.monotonic()
    for step in range(args.steps):
        if step % len(train) == 0:
            order = rng.permutation(len(train))
        view = train[order[step % len(train)]]
        degree = int(step >= args.steps // 4)
        rgb, alpha, _ = render_view(params, view, degree)
        mask = view["mask"]
        appearance = ((rgb - view["rgb"]).abs() * mask[..., None]).sum() / (
            3 * mask.sum()
        ).clamp_min(1)
        silhouette_error = F.binary_cross_entropy(
            alpha.clamp(1e-5, 1 - 1e-5), mask, reduction="none"
        )
        coverage = (silhouette_error * view["valid"]).sum() / view[
            "valid"
        ].sum().clamp_min(1)
        displacement = (params["means"] - centers).square().sum(1).mean()
        loss = appearance + 0.08 * coverage + 0.5 * displacement
        loss.backward()
        for optimizer in optimizers.values():
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
        if (step + 1) % 200 == 0:
            value = float(loss.detach())
            if not np.isfinite(value):
                raise ValueError("Actor loss is nonfinite")
            losses.append({"step": step + 1, "loss": value})
            print(losses[-1], flush=True)
    torch.cuda.synchronize()
    save_views(params, held, args.output / "renders", degree)
    write_ply(args.output / "actor.ply", params)
    result = {
        "method": "Tracked vehicle in canonical object coordinates",
        "seed": "Neutral-color visual hull",
        "training_crops": len(train),
        "heldout_poses": len(held),
        "steps": args.steps,
        "seconds": time.monotonic() - start,
        "loss_samples": losses,
        "gaussians": len(centers),
    }
    (args.output / "training.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--steps", type=int, default=1000)
    fit(parser.parse_args())
