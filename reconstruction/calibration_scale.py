"""Estimate COLMAP distance scale using the Tesla's synchronized speed telemetry."""

import argparse
import json
from pathlib import Path

import numpy as np
import pycolmap
from telemetry_timing import load_stream


def distance_from_speed(times, speed, start, end):
    if not times[0] <= start < end <= times[-1]:
        raise ValueError("Camera interval lies outside the telemetry clock")
    inside = (times > start) & (times < end)
    stamps = np.r_[start, times[inside], end]
    readings = np.interp(stamps, times, speed)
    return float(np.sum(np.diff(stamps) * (readings[1:] + readings[:-1]) / 2))


def fit_scale(intervals):
    data = np.array(
        [[i["trajectory_units"], i["speed_integral_meters"]] for i in intervals]
    )
    visual, meters = data.T
    denominator = float(visual @ visual)
    if denominator < 1e-8:
        raise ValueError("Stationary trajectory cannot constrain scale")
    return float(visual @ meters / denominator)


def estimate(sequence, model):
    clip = sequence["cameras"]["front"]
    samples = {str(Path(s["image"]).relative_to("images")): s for s in clip["samples"]}
    times, fields = load_stream(clip)
    # vehicleSpeedMps is protobuf field 4; proto3's omitted scalar is zero.
    if not any(4 in field for field in fields):
        raise ValueError("Tesla speed field is absent throughout the clip")
    speed = np.abs(np.asarray([field.get(4, 0.0) for field in fields]))
    front = sorted(
        (im for im in model.images.values() if im.name.startswith("front/")),
        key=lambda im: im.name,
    )
    intervals = []
    for first, second in zip(front, front[1:]):
        start, end = samples[first.name], samples[second.name]
        meters = distance_from_speed(
            times, speed, start["source_pts_seconds"], end["source_pts_seconds"]
        )
        units = float(
            np.linalg.norm(first.projection_center() - second.projection_center())
        )
        intervals.append(
            {
                "start_seconds": start["time_seconds"],
                "end_seconds": end["time_seconds"],
                "trajectory_units": units,
                "speed_integral_meters": meters,
            }
        )
    if len(intervals) < 4:
        raise ValueError("Insufficient temporal overlap for a held-out scale check")
    fit = fit_scale(intervals[::2])
    test = intervals[1::2]
    differences = np.array(
        [fit * i["trajectory_units"] - i["speed_integral_meters"] for i in test]
    )
    scale = fit_scale(intervals)
    baseline = {
        im.name.split("/")[0]: float(
            scale
            * np.linalg.norm(im.projection_center() - front[0].projection_center())
        )
        for im in model.images.values()
        if im.frame_id == front[0].frame_id
    }
    return {
        "meters_per_model_unit": scale,
        "front_to_sensor_meters": baseline,
        "intervals": intervals,
        "all_intervals_speed_integral_meters": sum(
            i["speed_integral_meters"] for i in intervals
        ),
        "alternating_interval_check": {
            "training_intervals": len(intervals[::2]),
            "test_intervals": len(test),
            "training_meters_per_unit": fit,
            "mean_absolute_error_meters": float(np.mean(abs(differences))),
            "max_absolute_error_meters": float(np.max(abs(differences))),
            "relative_absolute_distance_error": float(
                np.sum(abs(differences)) / sum(i["speed_integral_meters"] for i in test)
            ),
        },
        "scope": "Distance scale estimated from wheel-speed telemetry and front-camera center displacement. Camera placement, vehicle motion, timing, and scale have no independent surveyed reference.",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--rig", default="rig-opencv")
    args = parser.parse_args()
    if Path(args.rig).name != args.rig or args.rig in (".", ".."):
        raise ValueError("Expected a rig directory name")
    rig = args.sequence / args.rig
    sequence = json.loads((args.sequence / "sequence.json").read_text())
    report = estimate(sequence, pycolmap.Reconstruction(rig / "model"))
    output = args.sequence / (args.rig + "-telemetry-scale.json")
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "intervals"}, indent=2))


if __name__ == "__main__":
    main()
