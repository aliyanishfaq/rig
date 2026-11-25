"""Audit tracked observations against the detector output and actual source samples."""

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path


def validate_tracks(sequence_directory):
    tracks = json.loads((sequence_directory / "tracks.json").read_text())
    sequence = json.loads((sequence_directory / "sequence.json").read_text())
    detector = {
        camera: json.loads(
            (sequence_directory / "vehicle-detections" / (camera + ".json")).read_text()
        )
        for camera in sequence["cameras"]
    }
    observations = defaultdict(list)
    previous_time = -1.0
    if any(
        len(view["samples"]) != len(tracks["frames"])
        for view in sequence["cameras"].values()
    ):
        raise ValueError("Missing samples from the sequence")
    for index, frame in enumerate(tracks["frames"]):
        if frame["sample_id"] != index:
            raise ValueError("Sample identifiers must follow source order")
        if frame["time_seconds"] <= previous_time or set(frame["cameras"]) != set(
            detector
        ):
            raise ValueError("Incomplete or non-monotonic tracking timeline")
        previous_time = frame["time_seconds"]
        for camera, view in frame["cameras"].items():
            sample = sequence["cameras"][camera]["samples"][index]
            if (
                view["image"] != sample["image"]
                or view["actual_pts_seconds"] != sample["source_pts_seconds"]
                or frame["time_seconds"] != sample["time_seconds"]
            ):
                raise ValueError(
                    "Tracking image provenance differs from extracted sample"
                )
            ids = set()
            for observation in view["instances"]:
                identity = observation["track_id"]
                if identity in ids or not identity.startswith(camera + "-"):
                    raise ValueError("Duplicate identity or camera namespace mismatch")
                ids.add(identity)
                instance = {
                    key: observation[key]
                    for key in ["class_name", "confidence", "bbox", "polygon"]
                }
                if instance not in detector[camera][index]:
                    raise ValueError("Observation has no matching measured instance")
                for x, y in instance["polygon"]:
                    if not (
                        0 <= x < tracks["image_width"]
                        and 0 <= y < tracks["image_height"]
                    ):
                        raise ValueError("Mask vertex falls outside source image")
                observations[identity].append(index)
    rate = tracks["sample_rate"]
    details = {}
    for camera in detector:
        local = {
            identity: indices
            for identity, indices in observations.items()
            if identity.startswith(camera + "-")
        }
        if not local:
            details[camera] = {"tracks": 0, "observations": 0}
            continue
        longest = max(local, key=lambda identity: len(local[identity]))
        support = local[longest]
        details[camera] = {
            "tracks": len(local),
            "observations": sum(map(len, local.values())),
            "longest_supported_id": longest,
            "longest_id_observations": len(support),
            "longest_id_span_seconds": (support[-1] - support[0]) / rate,
            "median_observed_frames_per_track": float(
                statistics.median(map(len, local.values()))
            ),
        }
    report = {
        "timeline_samples": len(tracks["frames"]),
        "verified_observations": sum(map(len, observations.values())),
        "measurement_and_provenance_check": "passed",
        "per_camera": details,
        "limitations": "Identities are inferred within each camera. The checks compare masks to detections and cannot establish identity accuracy or detection recall.",
    }
    path = sequence_directory / "work" / "tracking-validation.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    print(json.dumps(validate_tracks(parser.parse_args().sequence), indent=2))
