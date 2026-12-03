"""Read shared vehicle-speed updates from Tesla H.264 SEI (dashcam.proto fields 3/4).

Matching a speed update between streams estimates the relative timestamp of the
metadata sample. Image exposure may have a sensor-specific delay.
"""

import argparse
import json
import struct
import subprocess
from pathlib import Path

import numpy as np
from rig_pipeline.reconstruction.sequence import ROOT

MARKER = b"BBB\x69"


def read_varint(data, offset):
    value = 0
    for shift in range(0, 70, 7):
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError("Overlong SEI varint")


def parse_metadata(nal):
    data = nal.replace(b"\x00\x00\x03", b"\x00\x00")
    offset = data.index(MARKER) + len(MARKER)
    fields = {}
    while offset < len(data) and data[offset] != 0x80:
        tag, offset = read_varint(data, offset)
        index, wire = divmod(tag, 8)
        if wire == 0:
            value, offset = read_varint(data, offset)
        elif wire in (1, 5):
            value = struct.unpack_from("<d" if wire == 1 else "<f", data, offset)[0]
            offset += 8 if wire == 1 else 4
        else:
            raise ValueError(f"Unrecognized field wire type {wire}")
        fields[index] = value
    return fields


class MissingTelemetryError(ValueError):
    """The encoded video contains no uniquely timed Tesla metadata samples."""


def load_stream(clip):
    path = ROOT / clip["source_relative_to_repo"]
    packets = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "packet=pts_time,pos,size",
                "-of",
                "json",
                str(path),
            ]
        )
    )["packets"]
    samples = []
    times = []
    with path.open("rb") as source:
        for packet in packets:
            source.seek(int(packet["pos"]))
            payload = source.read(int(packet["size"]))
            position = 0
            metadata = []
            while position < len(payload):
                size = int.from_bytes(payload[position : position + 4], "big")
                nal = payload[position + 4 : position + 4 + size]
                if not nal or len(nal) != size:
                    raise ValueError("Invalid AVC packet")
                if nal[0] & 31 == 6 and MARKER in nal[:12]:
                    metadata.append(parse_metadata(nal))
                position += 4 + size
            if len(metadata) != 1:
                # Recovered MP4s can end with a packet containing two SEIs.
                # Ambiguous samples have no role in clock matching.
                continue
            samples.append(metadata[0])
            times.append(float(packet["pts_time"]))
    times = np.asarray(times)
    if not len(times):
        raise MissingTelemetryError("No uniquely timed Tesla telemetry samples in the video")
    if np.any(np.diff(times) <= 0):
        raise ValueError(
            "SEI and presentation timestamps do not have a one-to-one monotonic correspondence"
        )
    return times, samples


def solve_offset(reference, target):
    def signature(fields):
        return tuple(fields.get(n, 0) for n in (4, 5, 6, 14, 15, 16))

    def changes(stream):
        result = {}
        last = None
        for stamp, fields in zip(*stream):
            key = signature(fields)
            if key != last:
                result.setdefault(key, []).append(stamp)
            last = key
        return result

    first, second = changes(reference), changes(target)
    # Unique telemetry transitions give unambiguous clock comparisons during stops.
    differences = [
        first[key][0] - second[key][0]
        for key in first.keys() & second.keys()
        if len(first[key]) == len(second[key]) == 1
    ]
    if len(differences) < 20:
        raise ValueError("Insufficient unique shared telemetry updates")
    median = float(np.median(differences))
    return {
        "shared_transitions": len(differences),
        "median_offset_seconds": median,
        "p10_p90_seconds": np.percentile(differences, [10, 90]).tolist(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    args = parser.parse_args()
    sequence = json.loads((args.sequence / "sequence.json").read_text())
    streams = {cam: load_stream(clip) for cam, clip in sequence["cameras"].items()}
    rows = {
        cam: solve_offset(streams["front"], stream) for cam, stream in streams.items()
    }
    (args.sequence / "telemetry-clock.json").write_text(
        json.dumps(rows, indent=2) + "\n"
    )
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
