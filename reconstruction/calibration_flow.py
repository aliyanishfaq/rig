"""Extend static tracks into adjacent training images with reversible patch matches."""

from collections import defaultdict

import cv2
import numpy as np


def match_patches(source, target, start, predicted):
    """Reject occlusions and drift with forward/backward and photometric checks."""
    settings = {
        "winSize": (17, 17),
        "maxLevel": 2,
        "flags": cv2.OPTFLOW_USE_INITIAL_FLOW,
        "criteria": (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 24, 0.01),
    }
    start = np.asarray(start, dtype=np.float32).reshape(-1, 1, 2)
    predicted = np.asarray(predicted, dtype=np.float32).reshape(-1, 1, 2)
    forward, good, error = cv2.calcOpticalFlowPyrLK(
        source, target, start, predicted.copy(), **settings
    )
    back, returned, _ = cv2.calcOpticalFlowPyrLK(
        target, source, forward, start.copy(), **settings
    )
    disparity = np.linalg.norm(predicted - forward, axis=2).ravel()
    cycle = np.linalg.norm(start - back, axis=2).ravel()
    valid = good.ravel().astype(bool) & returned.ravel().astype(bool)
    return forward[:, 0], valid & (cycle < 0.65) & (disparity < 12) & (
        error.ravel() < 12
    )


def extend_tracks(sequence, model, held, consensus=False):
    """Each source must be a training observation and every reserved destination is excluded."""
    cv2.setNumThreads(2)
    forbidden = {(point_id, image_id) for point_id, image_id, _ in held}
    measured = defaultdict(dict)
    for point_id, point in model.points3D.items():
        for observation in point.track.elements:
            image_id = observation.image_id
            if (point_id, image_id) in forbidden:
                continue
            image = model.images[image_id]
            measured[image_id][point_id] = image.points2D[
                observation.point2D_idx
            ].xy.copy()
    by_camera = defaultdict(list)
    for image_id, image in model.images.items():
        by_camera[image.name.split("/")[0]].append((image.name, image_id))
    for schedule in by_camera.values():
        schedule.sort()
        frames = [
            cv2.imread(str(sequence / "images" / name), cv2.IMREAD_GRAYSCALE)
            for name, _ in schedule
        ]
        masks = [
            cv2.imread(str(sequence / "masks" / (name + ".png")), cv2.IMREAD_GRAYSCALE)
            for name, _ in schedule
        ]
        for index, (_, target_id) in enumerate(schedule):
            target = model.images[target_id]
            candidates = defaultdict(list)
            for neighbor in (index - 2, index - 1, index + 1, index + 2):
                if neighbor < 0 or neighbor >= len(schedule):
                    continue
                source_id = schedule[neighbor][1]
                ids = [
                    point_id
                    for point_id in measured[source_id]
                    if (consensus or point_id not in measured[target_id])
                    and (point_id, target_id) not in forbidden
                ]
                if not ids:
                    continue
                source_pixels = np.asarray([measured[source_id][pid] for pid in ids])
                xyz = np.array([model.points3D[pid].xyz for pid in ids])
                transformed = target.cam_from_world() * xyz
                predicted = np.asarray(target.camera.img_from_cam(transformed))
                valid = (
                    (transformed[:, 2] > 0)
                    & np.all(predicted > 12, axis=1)
                    & (predicted[:, 0] < target.camera.width - 12)
                    & (predicted[:, 1] < target.camera.height - 12)
                )
                if not valid.any():
                    continue
                selected = np.flatnonzero(valid)
                pixels, matches = match_patches(
                    frames[neighbor],
                    frames[index],
                    source_pixels[selected],
                    predicted[selected],
                )
                for source_index, pixel in zip(selected[matches], pixels[matches]):
                    x, y = np.rint(pixel).astype(int)
                    if (
                        0 <= x < target.camera.width
                        and 0 <= y < target.camera.height
                        and masks[index][y, x]
                    ):
                        candidates[ids[source_index]].append(pixel)
            for point_id, matches in candidates.items():
                if point_id in measured[target_id]:
                    matches.append(measured[target_id][point_id])
                center = np.median(matches, axis=0)
                if np.max(np.linalg.norm(matches - center, axis=1)) < 2.5:
                    yield point_id, target_id, center
