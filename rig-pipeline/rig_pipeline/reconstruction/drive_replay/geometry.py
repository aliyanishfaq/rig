"""Transfer one physical camera rig and integrate recorded speed and heading on a local clock."""

import json

import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.ndimage import median_filter
from rig_pipeline.reconstruction.sequence import CAMERAS, timestamp
from rig_pipeline.reconstruction.telemetry_timing import load_stream, solve_offset


def mounting_poses(prior):
    calibration = json.loads(prior.read_text())
    first = min(v["sample"] for v in calibration["views"])
    poses = {
        v["camera"]: np.array(v["c2w"])
        for v in calibration["views"]
        if v["sample"] == first
    }
    if set(poses) != set(CAMERAS) or any(
        p.shape != (4, 4) or not np.isclose(np.linalg.det(p[:3, :3]), 1)
        for p in poses.values()
    ):
        raise ValueError("The fixed metric rig requires six complete rigid transforms")
    return poses


class Motion:
    def __init__(self, sequence):
        front = sequence["cameras"]["front"]
        self.start = sequence["origin_unix_seconds"] - timestamp(
            front["capture_start_utc"]
        )
        self.front_stream = load_stream(front)
        self.time, fields = self.front_stream
        if not any(4 in f for f in fields) or not all(13 in f for f in fields):
            raise ValueError("No usable synchronized vehicle speed and heading")
        speed = np.array([f.get(4, 0.0) for f in fields])
        heading = np.unwrap(np.radians([f[13] for f in fields]))
        heading = median_filter(heading, size=5, mode="nearest")
        h0 = np.interp(self.start, self.time, heading)
        self.yaw = h0 - heading
        self.xy = np.column_stack(
            [
                cumulative_trapezoid(speed * v, self.time, initial=0)
                for v in (np.cos(self.yaw), np.sin(self.yaw))
            ]
        )
        self.xy -= np.array(
            [np.interp(self.start, self.time, col) for col in self.xy.T]
        )
        self.distance = cumulative_trapezoid(abs(speed), self.time, initial=0)
        self.offsets = {"front": (0.0, "reference")}
        for cam, clip in sequence["cameras"].items():
            if cam == "front":
                continue
            try:
                measured = solve_offset(self.front_stream, load_stream(clip))
                self.offsets[cam] = (
                    measured["median_offset_seconds"],
                    "shared telemetry transitions",
                )
            except ValueError:
                nominal = timestamp(clip["capture_start_utc"]) - timestamp(
                    front["capture_start_utc"]
                )
                self.offsets[cam] = (nominal, "container timestamps")
        self.gps = None
        if all(11 in f and 12 in f for f in fields):
            lat, lon = np.radians([[f[11], f[12]] for f in fields]).T
            north = (lat - lat[0]) * 6371000.0
            east = (lon - lon[0]) * 6371000.0 * np.cos(lat[0])
            self.gps = np.column_stack(
                (
                    east * np.sin(h0) + north * np.cos(h0),
                    -east * np.cos(h0) + north * np.sin(h0),
                )
            )

    def pose(self, seconds):
        t = seconds + self.start
        if not self.time[0] - 0.04 <= t <= self.time[-1] + 0.04:
            raise ValueError("Pose requested outside vehicle telemetry")
        angle = np.interp(t, self.time, self.yaw)
        c, s = np.cos(angle), np.sin(angle)
        pose = np.eye(4)
        pose[:2, :2] = [[c, -s], [s, c]]
        pose[:2, 3] = [np.interp(t, self.time, col) for col in self.xy.T]
        return pose

    def diagnostics(self, duration):
        t = np.linspace(0, duration, 49) + self.start
        xy = np.stack([self.pose(float(v - self.start))[:2, 3] for v in t])
        report = {
            "distance_m": float(
                np.diff(np.interp(t[[0, -1]], self.time, self.distance))[0]
            ),
            "heading_change_deg": float(
                np.degrees(np.diff(np.interp(t[[0, -1]], self.time, self.yaw)))[0]
            ),
            "camera_clock_offsets_seconds": self.offsets,
        }
        if self.gps is not None:
            gps = np.column_stack([np.interp(t, self.time, col) for col in self.gps.T])
            report["gps_displacement_rms_difference_m"] = float(
                np.sqrt(np.mean(np.sum(((gps - gps[0]) - (xy - xy[0])) ** 2, axis=1)))
            )
        return report
