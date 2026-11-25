"""Rank indexed six-view clips by measured heading change while the car travels."""

import argparse
import json
from pathlib import Path
import subprocess
import numpy as np
from sequence import INDEX
from telemetry_timing import MARKER, parse_metadata


def sample_headers(clip, cadence=2):
    path = Path(clip["output"])
    intervals = ",".join(
        f"{second}%+#1" for second in range(0, int(clip["duration_seconds"]), cadence)
    )
    packets = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-read_intervals",
                intervals,
                "-show_entries",
                "packet=pts_time,pos,size",
                "-of",
                "json",
                str(path),
            ]
        )
    )["packets"]
    entries = {}
    with path.open("rb") as source:
        for packet in packets:
            position = int(packet["pos"])
            end = position + int(packet["size"])
            while position + 5 <= end:
                source.seek(position)
                size = int.from_bytes(source.read(4), "big")
                prefix = source.read(min(size, 12))
                if size <= 0 or position + 4 + size > end:
                    raise ValueError("Malformed AVC packet")
                if prefix[0] & 31 == 6 and MARKER in prefix:
                    source.seek(position + 4)
                    fields = parse_metadata(source.read(size))
                    entries[float(packet["pts_time"])] = fields
                    break
                position += size + 4
    return sorted(entries.items())


def rank(entries):
    t = np.array([stamp for stamp, _ in entries])
    speed = np.array([f.get(4, 0.0) for _, f in entries])
    heading = np.degrees(np.unwrap(np.radians([f[13] for _, f in entries])))
    candidates = []
    for left in range(len(t)):
        for right in range(left + 2, len(t)):
            dt = t[right] - t[left]
            if not 6 <= dt <= 16:
                continue
            distance = np.sum(
                np.diff(t[left : right + 1])
                * (speed[left:right] + speed[left + 1 : right + 1])
                / 2
            )
            if distance < 8 or min(speed[left : right + 1]) < 0.5:
                continue
            candidates.append(
                (abs(heading[right] - heading[left]), left, right, distance)
            )
    if not candidates:
        return None
    angle, left, right, distance = max(candidates)
    return dict(
        heading_change_deg=float(angle),
        signed_heading_change_deg=float(heading[right] - heading[left]),
        start_seconds=float(t[left]),
        end_seconds=float(t[right]),
        distance_meters=float(distance),
        median_speed_mps=float(np.median(speed[left : right + 1])),
        header_samples=len(t),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("segments", nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    index = json.loads(INDEX.read_text())
    clips = {c["id"]: c for c in index["clips"]}
    results = {}
    for event in index["events"]:
        for segment in event["segments"]:
            if (
                segment["id"] not in args.segments
                or len(segment["camera_clip_ids"]) != 6
            ):
                continue
            selected = [clips[i] for i in segment["camera_clip_ids"].values()]
            if any(
                not c["output"]
                or any(
                    flag.startswith(("damaged_", "visible_corruption"))
                    for flag in c["quality_flags"]
                )
                for c in selected
            ):
                continue
            entries = sample_headers(clips[segment["camera_clip_ids"]["front"]])
            if len(entries) > 2 and all(13 in fields for _, fields in entries):
                results[segment["id"]] = rank(entries)
    args.output.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
