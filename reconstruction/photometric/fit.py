"""Fit Rig's calibrated, static 3D Gaussian scene directly to the event's measured colors."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torch.nn import functional

if __package__:
    from .model import optimizers_for, seed_parameters, write_ply
    from .render import camera_tensors, export_orbit, render_holdouts, render_view
else:
    from model import optimizers_for, seed_parameters, write_ply
    from render import camera_tensors, export_orbit, render_holdouts, render_view


def read_dataset(bundle, device):
    rows = json.loads((bundle / "cameras.json").read_text())["views"]
    ids = [row["id"] for row in rows]
    if len(set(ids)) != len(ids) or any(
        Path(key).name != key or not key for key in ids
    ):
        raise ValueError("Each camera view requires a unique filename-safe identifier")
    train = []
    held = []
    for row in camera_tensors(rows, device):
        if row["split"] == "holdout":
            if row.get("image") or row.get("mask"):
                raise ValueError(
                    f"Held-out color and masks must be excluded from bundle: {row['id']}"
                )
            held.append(row)
            continue
        if row["split"] != "train":
            raise ValueError(f"Unknown camera split {row['split']}")
        with (
            Image.open(bundle / row["image"]) as photo,
            Image.open(bundle / row["mask"]) as mask_image,
        ):
            pixels = np.array(photo.convert("RGB"))
            mask = np.array(mask_image.convert("L")) > 0
        if (
            mask.shape != (row["height"], row["width"])
            or pixels.shape != (*mask.shape, 3)
            or mask.sum() < 100
        ):
            raise ValueError(f"Invalid rectified observations for {row['id']}")
        train.append(
            {
                **row,
                "target": torch.from_numpy(pixels).to(device),
                "valid": torch.from_numpy(mask).to(device),
            }
        )
    if not train or not held:
        raise ValueError("Both training views and held-out poses are required")
    return train, held


def add_sky_masks(train, folder, device):
    expected = {view["id"] + ".png" for view in train}
    if {p.name for p in folder.iterdir()} != expected:
        raise ValueError(
            "Sky supervision directory must contain exactly one mask per training view"
        )
    for view in train:
        with Image.open(folder / (view["id"] + ".png")) as source:
            sky = torch.from_numpy(np.array(source.convert("L")) > 0).to(device)
        if sky.shape != view["valid"].shape or (sky & view["valid"]).any():
            raise ValueError(
                f"Sky and measured static labels disagree for {view['id']}"
            )
        view["sky"] = sky
        view["sky_count"] = sky.sum().clamp_min(1)


def image_loss(rgb, alpha, view, sky_weight=0.0):
    target = view["target"].float() / 255
    valid = view["valid"].float()
    count = valid.sum().clamp_min(1)
    l1 = ((rgb - target).abs() * valid[..., None]).sum() / (3 * count)
    # Drop masked neighbors before comparing local contrast, so passing actors do not supervise the road.
    x = rgb.permute(2, 0, 1)[None]
    y = target.permute(2, 0, 1)[None]
    stats = functional.avg_pool2d(
        torch.cat([x, y, x.square(), y.square(), x * y], dim=1), 7, stride=3
    )
    mx, my, xx, yy, xy = stats.chunk(5, dim=1)
    vx, vy = (xx - mx.square()).clamp_min(0), (yy - my.square()).clamp_min(0)
    ssim = (
        (2 * mx * my + 0.01**2)
        * (2 * (xy - mx * my) + 0.03**2)
        / ((mx.square() + my.square() + 0.01**2) * (vx + vy + 0.03**2))
    ).clamp(-1, 1)
    neighborhoods = functional.avg_pool2d(valid[None, None], 7, stride=3) > 0.99999
    dissimilarity = ((1 - ssim) * neighborhoods).sum() / (
        3 * neighborhoods.sum()
    ).clamp_min(1)
    transparency = ((1 - alpha) * valid).sum() / count
    loss = 0.80 * l1 + 0.20 * dissimilarity + 0.025 * transparency
    if sky_weight:
        # Ray termination should approach zero when the segmentation saw unobstructed sky.
        loss = loss + sky_weight * (alpha * view["sky"]).sum() / view["sky_count"]
    return loss


@torch.no_grad()
def check_training_views(params, train, degree):
    # The same pinned training views are scored before and after optimization.
    examples = {}
    for camera in sorted({view["camera"] for view in train}):
        subset = [view for view in train if view["camera"] == camera]
        view = subset[len(subset) // 2]
        rgb, _, _ = render_view(params, view, degree)
        target = view["target"].float() / 255
        mse = (rgb[view["valid"]] - target[view["valid"]]).square().mean()
        examples[view["id"]] = float(-10 * torch.log10(mse.clamp_min(1e-12)))
    return examples


def train_scene(args):
    from gsplat import DefaultStrategy

    if args.steps < 1 or args.max_seconds < 1 or not torch.cuda.is_available():
        raise ValueError("Positive training budget and a CUDA device are required")
    rng = np.random.default_rng(args.seed)
    torch.manual_seed(args.seed)
    device = torch.device("cuda")
    train, held = read_dataset(args.bundle, device)
    if args.sky_weight < 0 or bool(args.sky_weight) != bool(args.sky_masks):
        raise ValueError(
            "Sky supervision requires a positive weight and the training-only mask directory"
        )
    if args.sky_masks:
        add_sky_masks(train, args.sky_masks, device)
    params = seed_parameters(
        args.bundle / "seed.npz", device, sparse_only=args.sparse_only
    )
    initial_count = len(params["means"])
    centers = np.asarray([v["c2w"] for v in train])[:, :3, 3]
    extent = float(
        max(
            2.0,
            np.percentile(
                np.linalg.norm(centers - np.median(centers, axis=0), axis=1), 95
            ),
        )
    )
    optimizers = optimizers_for(params, extent)
    strategy = DefaultStrategy(
        refine_start_iter=160,
        refine_stop_iter=int(args.steps * 0.73),
        refine_every=90,
        reset_every=100_000,
        grow_grad2d=0.00025,
        prune_opa=0.012,
    )
    strategy.check_sanity(params, optimizers)
    state = strategy.initialize_state(scene_scale=extent)
    means_lr = optimizers["means"].param_groups[0]["lr"]
    args.output.mkdir(parents=True, exist_ok=False)
    baseline = render_holdouts(
        params, held, 0, args.output / "baseline", args.output / "baseline-alpha"
    )
    start_scores = check_training_views(params, train, 0)
    torch.cuda.synchronize()
    start = time.monotonic()
    print(
        f"Training {initial_count:,} Gaussians from {len(train)} images; {len(held)} held poses",
        flush=True,
    )
    training_order = []
    history = []
    degree = 0
    loss_acc = torch.zeros((), device=device)
    completed = 0
    for step in range(1, args.steps + 1):
        if not training_order:
            training_order = rng.permutation(len(train)).tolist()
        view = train[training_order.pop()]
        degree = int(step > min(240, max(30, args.steps // 8)))
        rgb, alpha, info = render_view(params, view, degree)
        allow_growth = (
            len(params["means"]) < args.max_gaussians
            and step < strategy.refine_stop_iter
        )
        if allow_growth:
            strategy.step_pre_backward(params, optimizers, state, step, info)
        loss = image_loss(rgb, alpha, view, args.sky_weight)
        loss.backward()
        loss_acc += loss.detach()
        optimizers["means"].param_groups[0]["lr"] = means_lr * (
            0.12 ** (step / args.steps)
        )
        for optimizer in optimizers.values():
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
        if allow_growth:
            strategy.step_post_backward(
                params, optimizers, state, step, info, packed=True
            )
        completed = step
        if step % 50 == 0 or step == args.steps:
            batch_steps = step - (history[-1]["step"] if history else 0)
            loss_value = float(loss_acc) / batch_steps
            if not np.isfinite(loss_value):
                raise RuntimeError(f"Non-finite photometric loss at step {step}")
            history.append(
                {
                    "step": step,
                    "mean_loss": loss_value,
                    "gaussians": len(params["means"]),
                    "seconds": round(time.monotonic() - start, 2),
                }
            )
            print(json.dumps(history[-1]), flush=True)
            loss_acc.zero_()
            if time.monotonic() - start >= args.max_seconds:
                break
    torch.cuda.synchronize()
    duration = time.monotonic() - start
    write_ply(args.output / "scene.ply", params)
    trained = render_holdouts(
        params, held, degree, args.output / "renders", args.output / "alpha"
    )
    end_scores = check_training_views(params, train, degree)
    report = {
        "method": "First-party masked static 3DGS RGB fit with fixed calibrated cameras",
        "seed": args.seed,
        "steps_requested": args.steps,
        "steps_completed": completed,
        "optimization_seconds": duration,
        "device": torch.cuda.get_device_name(),
        "torch_version": torch.__version__,
        "training_views": [v["id"] for v in train],
        "heldout_pose_ids": [v["id"] for v in held],
        "trainable_camera_parameters": 0,
        "sparse_only": args.sparse_only,
        "sky_opacity_penalty": args.sky_weight,
        "initial_gaussians": initial_count,
        "final_gaussians": len(params["means"]),
        "trained_sh_degree": degree,
        "peak_gpu_allocated_bytes": torch.cuda.max_memory_allocated(),
        "untrained_reference_train_psnr_db": start_scores,
        "trained_reference_train_psnr_db": end_scores,
        "baseline_full_frame_alpha_coverage": baseline,
        "trained_full_frame_alpha_coverage": trained,
        "history": history,
        "orbit_description": "Unmeasured oblique arc from fitted static scene. No moving actor layer.",
    }
    (args.output / "training.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    export_orbit(params, train, degree, args.output)
    print(
        f"Completed {completed} optimizer steps. Scene and held-out renders saved.",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=2400)
    parser.add_argument("--max-seconds", type=float, default=660)
    parser.add_argument("--max-gaussians", type=int, default=600_000)
    parser.add_argument(
        "--sparse-only",
        action="store_true",
        help="Fit only from triangulated landmark seeds",
    )
    parser.add_argument(
        "--sky-masks", type=Path, help="Training-only eroded binary sky labels"
    )
    parser.add_argument("--sky-weight", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=43)
    train_scene(parser.parse_args())
