"""Validate the six original camera clips used by the upload pipeline."""

import json
import subprocess
from rig_pipeline.reconstruction.sequence import CAMERAS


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

