"""Assign per-camera identities and export actual observed masks at their original times."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from car_association import CameraTracker


def rear_body_candidate(camera, shape, detection):
    # The rear lens shows the Tesla's body around the field of view. The COCO
    # detector repeatedly labels that border and the road inside it as one car.
    if camera != "back":
        return False
    height, width = shape
    left, top, right, bottom = detection["bbox"]
    return (
        left < width * 0.10
        and right > width * 0.90
        and bottom > height * 0.90
        and (right - left) * (bottom - top) > width * height * 0.55
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    args = parser.parse_args()
    sequence = json.loads((args.sequence / "sequence.json").read_text())
    output_frames = []
    lengths = defaultdict(int)
    durations = defaultdict(list)
    dimensions = None
    excluded_rear_body = 0
    cv2.setNumThreads(2)
    for camera, detail in sequence["cameras"].items():
        detections = json.loads(
            (args.sequence / "vehicle-detections" / (camera + ".json")).read_text()
        )
        if len(detections) != len(detail["samples"]):
            raise ValueError(f"Detection count differs from sample count for {camera}")
        tracker = CameraTracker(camera)
        for index, (sample, instances) in enumerate(zip(detail["samples"], detections)):
            image = cv2.imread(str(args.sequence / sample["image"]))
            if image is None:
                raise ValueError(f"Unreadable sample {sample['image']}")
            if dimensions and dimensions != image.shape[:2]:
                raise ValueError(
                    "Expected all images in the pilot to share a resolution"
                )
            dimensions = image.shape[:2]
            if index >= len(output_frames):
                output_frames.append(
                    {
                        "sample_id": index,
                        "time_seconds": float(sample["time_seconds"]),
                        "cameras": {},
                    }
                )
            eligible = [
                item
                for item in instances
                if not rear_body_candidate(camera, dimensions, item)
            ]
            excluded_rear_body += len(instances) - len(eligible)
            observations = tracker.step(index, image, eligible)
            for observation in observations:
                lengths[observation["track_id"]] += 1
                durations[observation["track_id"]].append(index)
            output_frames[index]["cameras"][camera] = {
                "image": sample["image"],
                "actual_pts_seconds": sample["source_pts_seconds"],
                "instances": observations,
            }
    retained = {identifier for identifier, count in lengths.items() if count >= 3}
    observed = []
    for frame in output_frames:
        for view in frame["cameras"].values():
            view["instances"] = [
                observation
                for observation in view["instances"]
                if observation["track_id"] in retained
            ]
            observed.extend(view["instances"])
    associations = [item for item in observed if "prediction_iou" in item]
    rate = sequence["sample_rate"]
    statistics = {
        "tracks": len(retained),
        "excluded_rear_body_candidates": excluded_rear_body,
        "observations": len(observed),
        "duration_at_least_one_second": sum(
            max(durations[t]) - min(durations[t]) >= rate for t in retained
        ),
        "tracks_observed_at_least_one_second": sum(
            lengths[t] >= 1 + rate for t in retained
        ),
        "optical_flow_associations": sum(
            item["association"] == "optical_flow_and_appearance"
            for item in associations
        ),
        "all_associations": len(associations),
        "median_motion_prediction_iou": float(
            np.median([item["prediction_iou"] for item in associations])
        )
        if associations
        else None,
        "reacquired_after_gap": sum(item["prior_gap"] > 1 for item in associations),
        "discarded_short_tracks": len(lengths) - len(retained),
    }
    result = {
        "schema_version": 1,
        "sample_rate": rate,
        "image_width": dimensions[1],
        "image_height": dimensions[0],
        "identity_scope": "per_camera",
        "model": "torchvision Mask R-CNN ResNet-50 FPN v2 COCO_V1",
        "associations": "Hungarian assignment using mask optical flow, bbox motion and masked HSV appearance",
        "source_segment": sequence["segment_id"],
        "origin_unix_seconds": sequence["origin_unix_seconds"],
        "statistics": statistics,
        "frames": output_frames,
    }
    temporary = args.sequence / "tracks.json.tmp"
    temporary.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    temporary.replace(args.sequence / "tracks.json")
    print(json.dumps(statistics, indent=2))


if __name__ == "__main__":
    main()
