"""Reconstruct a moving replay from one indexed segment or six original Tesla MP4s."""

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from cross_clip.output import new_event_directory
from prepare_sequence import prepare
from sequence import CAMERAS, ROOT, select_segment

DATA = ROOT / "data/reconstruction"


def supplied_clips(videos, name):
    paths = [path.resolve(strict=True) for path in videos]
    if len({(p.stat().st_dev, p.stat().st_ino) for p in paths}) != len(CAMERAS):
        raise ValueError("Supply six distinct original camera videos")
    clips = {}
    for camera, path in zip(CAMERAS, paths):
        info = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=codec_name:stream_tags=creation_time:format=duration:format_tags=creation_time",
                    "-of",
                    "json",
                    str(path),
                ]
            )
        )
        stream = next(iter(info["streams"]), {})
        stamp = info["format"].get("tags", {}).get("creation_time") or stream.get(
            "tags", {}
        ).get("creation_time")
        if stream.get("codec_name") != "h264" or not stamp:
            raise ValueError(
                f"{camera} needs an original H.264 Tesla recording with a capture timestamp"
            )
        clips[camera] = {
            "id": camera,
            "output": str(path),
            "capture_start_utc": stamp,
            "duration_seconds": float(info["format"]["duration"]),
            "camera_basis": "supplied camera order",
            "group": name,
        }
    return {"id": name}, {"id": name, "missing_cameras": []}, clips


def reconstruct(args, event, segment, clips):
    import pycolmap
    from cross_clip.prepare import load_lenses
    from drive_replay.geometry import mounting_poses
    from drive_replay.prepare import build
    from drive_replay.publish import publish

    calibration = pycolmap.Reconstruction(args.lenses)
    # Camera objects borrow the reconstruction's native storage.
    lenses = load_lenses(calibration)
    mounts = mounting_poses(args.mounts)
    source_ticks = list(range(0, 8 * args.seconds + 1, 2))
    plan = {
        "context_ticks": source_ticks,
        "target_ticks": list(range(3, 8 * args.seconds, 8)) if args.for_world else [],
        "duration_seconds": args.seconds,
        "camera_sample_hz": 8,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with (
        new_event_directory(args.output) as ready,
        TemporaryDirectory(dir=args.output.parent) as directory,
    ):
        work = Path(directory)
        stage = work / "sequence"
        shutil.copyfile(args.adapter, work / "adapter.json")
        prepare(event, segment, clips, args.offset, args.seconds + 0.125, 8, 960, stage)
        build(work, stage, lenses, mounts, plan)
        # PyTorch and the COLMAP/OpenMP runtime use separate processes on macOS.
        subprocess.run(
            [
                sys.executable,
                "-m",
                "drive_replay.perception",
                str(work),
                str(work / "perception"),
                "--segments",
                segment["id"],
            ],
            check=True,
        )
        ready.mkdir()
        publish(work, segment["id"], ready)
        if args.for_world:
            from world_refinement.bundle import build as prepare_world_bundle

            # Keep the rectified context and independent test exposures for subsequent scene fits.
            archive = ready / "observations"
            (work / segment["id"]).rename(archive)
            prepare_world_bundle(archive, ready, ready / "bundle")
    print(args.output.resolve(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New replay directory")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--segment", help="Six-camera segment ID from the Rig archive")
    source.add_argument(
        "--videos", nargs=6, type=Path, metavar=tuple(c.upper() for c in CAMERAS)
    )
    parser.add_argument("--seconds", type=int, default=24)
    parser.add_argument("--offset", type=float, default=4)
    parser.add_argument(
        "--for-world",
        action="store_true",
        help="Keep calibrated observations, reserve separate exposures, and prepare the Gaussian fitting bundle",
    )
    parser.add_argument(
        "--lenses", type=Path, default=DATA / "alignment-002/rig-opencv/model"
    )
    parser.add_argument(
        "--mounts",
        type=Path,
        default=DATA / "photometric-001/training-input/cameras.json",
    )
    parser.add_argument(
        "--adapter", type=Path, default=DATA / "drive-replay-002/adapter.json"
    )
    parser.add_argument(
        "--complete-with",
        type=Path,
        help="Shared Rig completion checkpoint directory on a prepared CUDA workstation",
    )
    parser.add_argument(
        "--completed-output",
        type=Path,
        help="New separate directory for completed replay assets",
    )
    parser.add_argument(
        "--wan", type=Path, help="Local Wan2.1-VACE-1.3B Diffusers snapshot"
    )
    parser.add_argument(
        "--tripo-weights", type=Path, help="Local TripoSR checkpoint directory"
    )
    args = parser.parse_args()
    completion_args = [
        args.complete_with,
        args.completed_output,
        args.wan,
        args.tripo_weights,
    ]
    if any(completion_args) and not all(completion_args):
        parser.error(
            "Completion requires --complete-with, --completed-output, --wan and --tripo-weights"
        )
    if args.completed_output and args.completed_output.exists():
        parser.error(f"Completed output already exists: {args.completed_output}")
    if args.seconds < 1 or not math.isfinite(args.offset) or args.offset < 0:
        parser.error(
            "Seconds must be a positive integer and offset must be finite and nonnegative"
        )
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}")
    if not args.output.name or args.output.name in {
        ".",
        "..",
        "sequence",
        "perception",
    }:
        parser.error("Choose a distinct name for the new replay folder")
    bundle = (
        select_segment(args.segment)
        if args.segment
        else supplied_clips(args.videos, args.output.name)
    )
    reconstruct(args, *bundle)
    if args.complete_with:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "completion.pipeline",
                "complete",
                str(args.output),
                str(args.complete_with),
                str(args.completed_output),
                "--wan",
                str(args.wan),
                "--tripo-weights",
                str(args.tripo_weights),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
