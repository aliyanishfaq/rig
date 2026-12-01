"""Package a portable time-indexed metric reconstruction containing only context imagery."""

import argparse
import json
import os
import shutil
from pathlib import Path

import cv2
import numpy as np
from cross_clip.output import new_event_directory
from drive_replay.actors import build_tracks, metric_depth
from drive_replay.surfaces import (
    VOXEL,
    fuse_background,
    observation_grid,
    pixel_grid,
    vertices,
)
from sequence import CAMERAS


def publish(run, segment, output, cameras=CAMERAS):
    folder = run / segment
    predictions = run / "perception" / segment
    rig = json.loads((folder / "rig.json").read_text())
    adapter = json.loads((run / "adapter.json").read_text())
    cv2.setNumThreads(2)
    tracks, joins, detections = build_tracks(folder, predictions, rig, adapter, cameras)
    lookup = {source: t for t in tracks for source in t["sources"]}
    support = {
        t["id"]: {round(p["t"] * rig["tick_hz"]) for p in t["poses"]} for t in tracks
    }
    background_points = []
    background_colors = []
    background_times = []
    x, y = pixel_grid(rig["width"], rig["height"])
    for cam in cameras:
        (output / "frames" / cam).mkdir(parents=True)
        # Preserve the observed masks for optional image-to-3D completion on a future machine.
        shutil.copyfile(
            predictions / cam / "instances.json",
            output / "frames" / cam / "instances.json",
        )
        shutil.copyfile(
            folder / f"valid-{cam}.png", output / "frames" / cam / "valid.png"
        )
        camera = rig["cameras"][cam]
        K = np.array(camera["K"])
        poses = {r["tick"]: np.array(r["c2w"]) for r in camera["frames"]}
        valid = cv2.imread(str(folder / f"valid-{cam}.png"), cv2.IMREAD_GRAYSCALE) > 0
        for tick in rig["context_ticks"]:
            dest = output / "frames" / cam / f"{tick:03}"
            depth = metric_depth(predictions, cam, tick, adapter)
            active = {
                source: t["id"]
                for source, t in lookup.items()
                if tick in support[t["id"]]
            }
            grid = observation_grid(depth, valid, detections[cam][tick], active)
            grid.astype("<u2").tofile(dest.with_suffix(".bin"))
            image = folder / "inputs" / cam / f"{tick:03}.jpg"
            os.link(image, dest.with_suffix(".jpg"))
            # Within each voxel, observations must come from more than one
            # instant to enter the persistent map.
            if tick % 4 == 0:
                world, _ = vertices(grid, K, poses[tick], rig["width"], rig["height"])
                sample = grid[::2, ::2]
                good = (
                    (sample[:, :, 1] == 0)
                    & (sample[:, :, 0] > 180)
                    & (sample[:, :, 0] < 6500)
                )
                colors = cv2.imread(str(image))[y[::2, ::2], x[::2, ::2], ::-1]
                background_points.append(world[::2, ::2][good])
                background_colors.append(colors[good])
                background_times.append(np.full(good.sum(), tick, dtype=np.uint16))
    size = fuse_background(
        background_points, background_colors, background_times, output / "world.bin"
    )
    ticks = set(rig["context_ticks"])
    info = {
        "schema": 1,
        "duration_seconds": (rig["context_ticks"][-1] - rig["context_ticks"][0])
        / rig["tick_hz"],
        "width": rig["width"],
        "height": rig["height"],
        "tick_hz": rig["tick_hz"],
        "ticks": rig["context_ticks"],
        "cameras": {
            c: {
                "K": rig["cameras"][c]["K"],
                "poses": [
                    r["c2w"] for r in rig["cameras"][c]["frames"] if r["tick"] in ticks
                ],
            }
            for c in cameras
        },
        "world_points": size,
        "voxel_m": VOXEL,
        "tracks": tracks,
        "cross_camera_joins": joins,
        "segment": segment,
        "session": rig["event"],
        "image_tracks": {
            c: [
                [[d["track_id"], *d["bbox"]] for d in detections[c][t] if d["track_id"]]
                for t in rig["context_ticks"]
            ]
            for c in cameras
        },
    }
    (output / "scene.json").write_text(json.dumps(info, separators=(",", ":")) + "\n")
    print(
        segment,
        "persistent map",
        size,
        "3D tracks",
        len(tracks),
        "moving",
        sum(t["motion_supported"] for t in tracks),
        "cross camera",
        sum(len(t["cameras"]) > 1 for t in tracks),
        flush=True,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("segments", nargs="+")
    args = p.parse_args()
    target = args.run / "replays"
    target.mkdir(exist_ok=True)
    for seg in args.segments:
        with new_event_directory(target / seg) as out:
            out.mkdir()
            publish(args.run, seg, out)


if __name__ == "__main__":
    main()
