"""Associate vehicle instances in one camera using appearance, position and optical flow."""

from dataclasses import dataclass

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment


def box_iou(first, second):
    intersection_size = np.maximum(
        np.minimum(first[2:], second[2:]) - np.maximum(first[:2], second[:2]), 0
    )
    intersection = np.prod(intersection_size)
    union = (
        np.prod(first[2:] - first[:2]) + np.prod(second[2:] - second[:2]) - intersection
    )
    return float(intersection / max(union, 1))


def appearance(hsv, detection):
    mask = np.zeros(hsv.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.array(detection["polygon"], np.int32)], 255)
    histogram = cv2.calcHist(
        [hsv], [0, 1, 2], mask, [8, 4, 8], [0, 180, 0, 256, 0, 256]
    ).reshape(-1)
    return histogram / max(float(histogram.sum()), 1.0)


@dataclass
class TrackState:
    identifier: str
    frame: int
    box: np.ndarray
    velocity: np.ndarray
    histogram: np.ndarray
    polygon: np.ndarray
    class_name: str


def flow_predictions(previous, current, states, index):
    """Use only bidirectionally consistent corners inside each object's last mask."""
    if previous is None:
        return {}
    corners = []
    groups = []
    for position, state in enumerate(states):
        if state.frame != index - 1:
            continue
        mask = np.zeros(current.shape, np.uint8)
        cv2.fillPoly(mask, [state.polygon], 255)
        points = cv2.goodFeaturesToTrack(
            previous, maxCorners=45, qualityLevel=0.012, minDistance=3, mask=mask
        )
        if points is not None:
            groups.extend([position] * len(points))
            corners.append(points)
    if not corners:
        return {}
    original = np.concatenate(corners)
    settings = {"winSize": (19, 19), "maxLevel": 3}
    later, good_a, _ = cv2.calcOpticalFlowPyrLK(
        previous, current, original, None, **settings
    )
    earlier, good_b, _ = cv2.calcOpticalFlowPyrLK(
        current, previous, later, None, **settings
    )
    returned = np.linalg.norm((earlier - original).reshape(-1, 2), axis=1)
    valid = good_a.ravel().astype(bool) & good_b.ravel().astype(bool) & (returned < 1.2)
    displacements = (later - original).reshape(-1, 2)
    result = {}
    for position in set(groups):
        motions = displacements[(np.asarray(groups) == position) & valid]
        if len(motions) < 3:
            continue
        shift = np.median(motions, axis=0)
        residual = np.linalg.norm(motions - shift, axis=1)
        if np.median(residual) < max(4.0, np.linalg.norm(shift) * 0.25):
            result[position] = shift
    return result


def match_cost(state, predicted, detection, histogram, missing_frames):
    if (state.class_name == "motorcycle") != (detection["class_name"] == "motorcycle"):
        return np.inf
    box = np.asarray(detection["bbox"], float)
    dimensions = np.maximum(predicted[2:] - predicted[:2], 1.0)
    change = (box[2:] - box[:2]) / dimensions
    if np.any(change < 0.48) or np.any(change > 2.05):
        return np.inf
    displacement = ((box[:2] + box[2:]) - (predicted[:2] + predicted[2:])) * 0.5
    center_error = np.linalg.norm(displacement / np.maximum(dimensions, 10.0))
    overlap = box_iou(box, predicted)
    color_error = float(
        np.sqrt(max(0.0, 1.0 - np.sqrt(state.histogram * histogram).sum()))
    )
    if center_error > 0.65 or (overlap < 0.12 and color_error > 0.38):
        return np.inf
    return (
        0.53 * (1 - overlap)
        + 0.24 * min(center_error, 1)
        + 0.23 * color_error
        + 0.035 * missing_frames
    )


class CameraTracker:
    def __init__(self, camera):
        self.camera = camera
        self.states = []
        self.last_gray = None
        self.next_identifier = 1

    def step(self, index, image, detections):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        histograms = [appearance(hsv, detection) for detection in detections]
        self.states = [state for state in self.states if index - state.frame <= 4]
        shifts = flow_predictions(self.last_gray, gray, self.states, index)
        dispatch = {}
        costs = np.full((len(self.states), len(detections)), 1e4)
        predictions = []
        for i, state in enumerate(self.states):
            gap = index - state.frame
            shift = shifts.get(i, state.velocity * gap)
            predicted = state.box + np.tile(shift, 2)
            predictions.append(predicted)
            for j, (detection, histogram) in enumerate(zip(detections, histograms)):
                cost = match_cost(state, predicted, detection, histogram, gap - 1)
                if cost <= 0.72:
                    costs[i, j] = cost
        for i, j in zip(*linear_sum_assignment(costs)):
            if costs[i, j] < 1e4:
                dispatch[j] = i
        observations = []
        for j, detection in enumerate(detections):
            box = np.asarray(detection["bbox"], float)
            polygon = np.array(detection["polygon"], np.int32)
            if j in dispatch:
                i = dispatch[j]
                state = self.states[i]
                gap = index - state.frame
                velocity = (
                    ((box[:2] + box[2:]) - (state.box[:2] + state.box[2:])) * 0.5 / gap
                )
                state.velocity = 0.7 * velocity + 0.3 * state.velocity
                state.histogram = 0.7 * state.histogram + 0.3 * histograms[j]
                state.frame, state.box, state.polygon = index, box, polygon
                basis = (
                    "optical_flow_and_appearance"
                    if i in shifts
                    else "velocity_and_appearance"
                )
                metadata = {
                    "association": basis,
                    "prior_gap": gap,
                    "prediction_iou": round(box_iou(predictions[i], box), 3),
                }
            else:
                if detection["confidence"] < 0.48:
                    continue
                identifier = f"{self.camera}-{self.next_identifier:04d}"
                self.next_identifier += 1
                state = TrackState(
                    identifier,
                    index,
                    box,
                    np.zeros(2),
                    histograms[j],
                    polygon,
                    detection["class_name"],
                )
                self.states.append(state)
                metadata = {"association": "new_detection"}
            observations.append({**detection, "track_id": state.identifier, **metadata})
        self.last_gray = gray
        return observations
