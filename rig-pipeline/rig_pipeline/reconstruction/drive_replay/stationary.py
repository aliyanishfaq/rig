"""Verify a stationary rig visually when a Tesla clip contains no vehicle telemetry."""

import cv2
import numpy as np
from rig_pipeline.reconstruction.sequence import timestamp


def reference_features(image):
    corners = cv2.goodFeaturesToTrack(image, 300, 0.012, 8)
    if corners is None or len(corners) < 30:
        return None
    return corners


def measure(reference, current, features):
    latest, ok, _ = cv2.calcOpticalFlowPyrLK(reference, current, features, None)
    back, back_ok, _ = cv2.calcOpticalFlowPyrLK(current, reference, latest, None)
    original = features[:, 0]
    good = (
        (ok[:, 0] > 0)
        & (back_ok[:, 0] > 0)
        & (np.linalg.norm(back[:, 0] - original, axis=1) < 0.7)
    )
    xy = original[good]
    if len(xy) < 36:
        return None
    if (
        np.ptp(xy[:, 0]) < reference.shape[1] * 0.45
        or np.ptp(xy[:, 1]) < reference.shape[0] * 0.25
    ):
        return None
    return float(np.percentile(np.linalg.norm(latest[good, 0] - xy, axis=1), 75))


def read_frame(path):
    return cv2.resize(
        cv2.imread(str(path), cv2.IMREAD_GRAYSCALE),
        (480, 300),
        interpolation=cv2.INTER_AREA,
    )


class StationaryMotion:
    def __init__(self, meta, source, ticks):
        cameras = meta["cameras"]
        front = timestamp(cameras["front"]["capture_start_utc"])
        self.start = meta["origin_unix_seconds"] - front
        self.offsets = {
            cam: (timestamp(clip["capture_start_utc"]) - front, "container timestamps")
            for cam, clip in cameras.items()
        }
        per_tick = {i: [] for i in ticks[1:]}
        for cam in cameras.values():
            frames = {
                s["sample_id"]: source / s["image"]
                for s in cam["samples"]
                if s["sample_id"] in ticks
            }

            reference = read_frame(frames[ticks[0]])
            features = reference_features(reference)
            if features is None:
                continue
            for i in ticks[1:]:
                d = measure(reference, read_frame(frames[i]), features)
                if d is not None:
                    per_tick[i].append(d)
        if not per_tick or any(
            len(row) < 4 or max(row) > 1.5 or np.median(row) > 0.65
            for row in per_tick.values()
        ):
            raise ValueError(
                "Missing vehicle telemetry and insufficient six-camera evidence for a stationary rig"
            )
        self.worst = max(max(row) for row in per_tick.values())

    def pose(self, _seconds):
        return np.eye(4)

    def diagnostics(self, _duration):
        return {
            "distance_m": 0.0,
            "heading_change_deg": 0.0,
            "camera_clock_offsets_seconds": self.offsets,
            "motion_source": "stationary rig supported by multi-camera image tracks",
            "max_camera_p75_flow_px_at_480px": self.worst,
        }
