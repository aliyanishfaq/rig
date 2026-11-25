"""Publish a complete local replay, retaining earlier versions for comparison."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

import numpy as np
import pycolmap

from replay_reference import write_references
from world_points import camera_pose


def read(path):
    return json.loads(path.read_text())


def camera_path(model_path, frame_rate, window):
    model = pycolmap.Reconstruction(model_path)
    views = {image.name: image for image in model.images.values() if image.has_pose}
    reference = views[f"front/{round(window[0] * frame_rate):06d}.jpg"].cam_from_world()
    flip = np.diag([1, -1, -1])
    rotation, translation = (
        flip @ reference.rotation.matrix(),
        flip @ reference.translation,
    )
    poses = {}
    vertical_fov = {}
    for name, image in sorted(views.items()):
        camera, stem = name.split("/")
        if camera not in vertical_fov:
            lens = model.cameras[image.camera_id]
            edges = lens.cam_from_img(
                np.array([[lens.width / 2, 0.5], [lens.width / 2, lens.height - 0.5]])
            )
            fov = np.degrees(np.diff(np.arctan(edges[:, 1])))[0]
            if np.isfinite(fov) and 0 < fov < 179:
                vertical_fov[camera] = float(fov)
        time = int(Path(stem).stem) / frame_rate - window[0]
        if 0 <= time <= window[1] - window[0]:
            poses.setdefault(time, {})[camera] = camera_pose(
                image, rotation, translation
            )
    if not poses or any(len(views) != 6 for views in poses.values()):
        raise ValueError("Incomplete six-camera path")
    return [
        {"t": time, "cameras": views} for time, views in sorted(poses.items())
    ], vertical_fov


def check_patch(patch, directory):
    def asset(key):
        path = (directory / patch[key]).resolve()
        path.relative_to(directory.resolve())
        return path

    vertices = np.fromfile(asset("vertices"), dtype="<f4")
    indices = np.fromfile(asset("indices"), dtype="<u4")
    if not len(vertices) or len(vertices) % 5 or not np.isfinite(vertices).all():
        raise ValueError(f"Invalid textured vertices in {patch['vertices']}")
    if not len(indices) or len(indices) % 3 or indices.max() >= len(vertices) // 5:
        raise ValueError(f"Invalid textured triangles in {patch['indices']}")
    if not asset("texture").is_file():
        raise ValueError(f"Missing texture {patch['texture']}")


def check_tracks(manifest, directory):
    for track in manifest["tracks"]:

        def array(key, dtype):
            path = (directory.parent / track[key]).resolve()
            path.relative_to(directory.resolve())
            return np.fromfile(path, dtype=dtype)

        points = array("shape", "<f4")
        if len(points) != track["point_count"] * 6 or not np.isfinite(points).all():
            raise ValueError(f"Invalid vehicle surface {track['id']}")
        if track.get("triangles"):
            indices = array("triangles", "<u4")
            if (
                len(indices) != track["index_count"]
                or len(indices) % 3
                or indices.max() >= track["point_count"]
            ):
                raise ValueError(f"Invalid vehicle mesh {track['id']}")
        if track.get("texture_patch"):
            check_patch(track["texture_patch"], directory.parent)
        times = np.array([sample["t"] for sample in track["samples"]])
        angles = np.array([sample.get("yaw", 0.0) for sample in track["samples"]])
        if (
            not np.isfinite(angles).all()
            or np.any(times < 0)
            or np.any(times > manifest["duration_seconds"])
        ):
            raise ValueError(f"Invalid pose time or heading {track['id']}")
        positions = np.array([sample["position"] for sample in track["samples"]])
        if (
            not len(times)
            or np.any(np.diff(times) <= 0)
            or not np.isfinite(times).all()
            or not np.isfinite(positions).all()
        ):
            raise ValueError(f"Invalid vehicle trajectory {track['id']}")


def publish(args):
    archive = args.sequence / "replays"
    archive.mkdir(exist_ok=True)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        raise ValueError("Invalid local replay name")
    destination = archive / args.name
    if destination.exists():
        raise FileExistsError(destination)
    source = read(args.sequence / "sequence.json")
    surface = read(args.surfaces / "manifest.json")
    tracks = read(args.tracks / "manifest.json")
    calibration = args.sequence / args.calibration
    report = read(calibration / "report.json")
    if surface["calibration"] != args.calibration or Path(tracks["calibration"]).parts[
        -2:
    ] != (args.calibration, "model"):
        raise ValueError(
            "Static geometry and vehicle tracks must use the same calibration"
        )
    window = report["window_seconds"]
    duration = window[1] - window[0]
    if (
        tracks["duration_seconds"] != duration
        or abs(
            tracks["origin_unix_seconds"] - source["origin_unix_seconds"] - window[0]
        )
        > 0.001
    ):
        raise ValueError("Time origins differ")
    if not tracks["tracks"]:
        raise ValueError("A tracked replay needs at least one vehicle")
    poses, vertical_fov = camera_path(
        calibration / "model", source["sample_rate"], window
    )
    score = report["after_holdout"]["fraction_within_3_pixels"]
    scene = {
        "duration_seconds": duration,
        "poses": poses,
        "vertical_fov_degrees": vertical_fov,
        "calibration": args.calibration,
    }
    scene["calibration_summary"] = (
        f"The displayed rig places {score:.1%} of reserved landmarks within 3 pixels. Target 80%."
    )
    timing_path = args.sequence / "rig-exposure-checked/report.json"
    if timing_path.exists():
        timing = read(timing_path)
        if (
            timing["window_seconds"] == window
            and timing["after_holdout"]["reserved_observations"]
            == report["after_holdout"]["reserved_observations"]
        ):
            comparison = timing["after_holdout"]["fraction_within_3_pixels"]
            scene["calibration_summary"] = (
                f"The displayed rig places {score:.1%} of reserved landmarks within 3 pixels. Timing correction reaches {comparison:.1%}. Target 80%."
            )
    scale_path = args.sequence / (args.calibration + "-telemetry-scale.json")
    if scale_path.is_file():
        scale = read(scale_path)
        scene["meters_per_display_unit"] = scale["meters_per_model_unit"] / 10
        scene["calibration_summary"] += (
            f" Scale estimated from {scale['all_intervals_speed_integral_meters']:.0f} m of recorded travel."
        )
    with TemporaryDirectory(dir=archive) as temp:
        stage = Path(temp) / "bundle"
        stage.mkdir()
        observations = write_references(args.observations, stage / "reference")
        if any(
            len(frames) != round(duration * observations["sample_rate"]) + 1
            for frames in observations["cameras"].values()
        ):
            raise ValueError("Reference and replay durations differ")
        shutil.copytree(args.surfaces, stage / "surfaces")
        shutil.copytree(args.tracks, stage / "tracks")
        for patch in surface["patches"]:
            check_patch(patch, stage / "surfaces")
        check_tracks(tracks, stage / "tracks")
        (stage / "scene.json").write_text(json.dumps(scene, allow_nan=False))
        (stage / "observations.json").write_text(
            json.dumps(observations, separators=(",", ":"), allow_nan=False)
        )
        stage.rename(destination)
        pointer = Path(temp) / "active.json"
        pointer.write_text(json.dumps({"base": f"/replay-data/{args.name}/"}))
        os.replace(pointer, archive / "active.json")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--calibration", default="rig-opencv")
    parser.add_argument("--surfaces", type=Path, required=True)
    parser.add_argument("--tracks", type=Path, required=True)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--name", required=True)
    print(publish(parser.parse_args()))
