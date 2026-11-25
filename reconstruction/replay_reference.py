"""Package the exact detector inputs so a paused overlay always matches its image."""

import json
from pathlib import Path
import shutil


def write_references(observations_path, destination):
    source = json.loads(observations_path.read_text())
    width, height = source["image_width"], source["image_height"]
    frames = source["frames"]
    camera_names = list(frames[0]["cameras"])
    root = observations_path.resolve().parent
    detections = {camera: [] for camera in camera_names}
    reference = {camera: [] for camera in camera_names}
    for camera in camera_names:
        (destination / camera).mkdir(parents=True)
    for index, frame in enumerate(frames):
        if frame["sample_id"] != index or set(frame["cameras"]) != set(camera_names):
            raise ValueError(f"Incomplete reference frame {index}")
        for camera, view in frame["cameras"].items():
            image = (root / view["image"]).resolve()
            image.relative_to(root / "images" / camera)
            name = Path(camera) / f"{index:06d}.jpg"
            shutil.copyfile(image, destination / name)
            reference[camera].append(str(name))
            detections[camera].append(
                [[obj["track_id"], *obj["bbox"]] for obj in view["instances"]]
            )
    (destination / "manifest.json").write_text(json.dumps({"cameras": reference}))
    return {
        "sample_rate": source["sample_rate"],
        "width": width,
        "height": height,
        "cameras": detections,
    }
