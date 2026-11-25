"""Report registration coverage of the largest learned sparse component per sequence."""

import argparse
import json
from collections import Counter
from pathlib import Path

from geometry_metrics import saved_sparse_components


def read_report(path, expected_status):
    report = json.loads(path.read_text())
    if report["status"] != expected_status:
        raise ValueError(f"{path}: expected {expected_status}, got {report['status']}")
    return report


def sampled_views(sequence, frames):
    """Resolve matched image names to nominal event times, never per-stream video PTS."""
    source = {
        frame["image"]: (camera, frame["time_seconds"])
        for camera, details in sequence["cameras"].items()
        for frame in details["samples"]
    }
    attempted = {}
    for frame in frames:
        name = Path(frame["image"]).relative_to("images").as_posix()
        observation = (frame["camera"], frame["time_seconds"])
        if source.get(frame["image"]) != observation:
            raise ValueError(
                f"Matched frame disagrees with extraction manifest: {name}"
            )
        if name in attempted:
            raise ValueError(f"Duplicate matched image: {name}")
        attempted[name] = observation
    if not attempted or len(set(attempted.values())) != len(attempted):
        raise ValueError("Expected one attempted image per sampled camera and time")
    if {camera for camera, _ in attempted.values()} != set(sequence["cameras"]):
        raise ValueError("Sampling manifest is missing an input camera")
    return attempted


def evaluate(sequence_dir):
    sequence = read_report(
        sequence_dir / "sequence.json", "frames_ready_calibration_pending"
    )
    matching = read_report(
        sequence_dir / "learned-matches/report.json", "ready_for_geometric_verification"
    )
    geometry_dir = sequence_dir / "learned-geometry"
    geometry = read_report(geometry_dir / "report.json", "diagnostic_not_calibration")
    attempted = sampled_views(sequence, matching["frames"])
    components = {}
    # COLMAP renumbers saved components; the mapper's in-memory IDs can differ.
    # Compare an unordered inventory before scoring the actual registered image IDs.
    expected_inventory = Counter(
        (summary["images"], summary["points"]) for summary in geometry["models"]
    )
    actual_inventory = Counter()
    sparse_dir = geometry_dir / "sparse"
    for component_id, model in saved_sparse_components(sparse_dir):
        names = {model.images[image_id].name for image_id in model.reg_image_ids()}
        if not names <= attempted.keys():
            raise ValueError(
                f"{sparse_dir / str(component_id)}: component contains images outside the matching manifest"
            )
        actual_inventory[(len(names), model.num_points3D())] += 1
        components[component_id] = names
    if actual_inventory != expected_inventory:
        raise ValueError(
            f"{sparse_dir}: saved component inventory disagrees with geometry report"
        )

    # Tie-break by component ID so report order cannot affect coverage.
    largest = min(
        components, key=lambda key: (-len(components[key]), key), default=None
    )
    registered = {attempted[name] for name in components.get(largest, set())}
    camera_counts = Counter(camera for camera, _ in registered)
    attempted_per_camera = Counter(camera for camera, _ in attempted.values())
    per_camera = {
        camera: {
            "registered": camera_counts[camera],
            "attempted": count,
            "coverage": camera_counts[camera] / count,
        }
        for camera, count in sorted(attempted_per_camera.items())
    }
    instants = {time for _, time in attempted.values()}
    registered_per_time = Counter(time for _, time in registered)
    return {
        "event_id": sequence["event_id"],
        "segment_id": sequence["segment_id"],
        "component_count": len(components),
        "largest_component_id": largest,
        "attempted_images": len(attempted),
        "registered_images": len(registered),
        "input_camera_count": len(per_camera),
        "registered_camera_count": len(camera_counts),
        "per_camera": per_camera,
        "worst_camera_coverage": min(item["coverage"] for item in per_camera.values()),
        "sampled_instants": len(instants),
        "all_cameras_registered_instants": sum(
            count == len(per_camera) for count in registered_per_time.values()
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sequences", type=Path, nargs="+")
    args = parser.parse_args()
    results = [evaluate(path) for path in args.sequences]
    print(
        json.dumps(
            {"metric": "largest_component_registration_coverage", "sequences": results},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
