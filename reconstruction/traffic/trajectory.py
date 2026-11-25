"""Filter isolated contact errors and smooth measured trajectories across short intervals."""

from collections import defaultdict

import numpy as np
from scipy.signal import savgol_filter

MAX_GAP = 0.5


def contiguous_runs(times):
    return np.split(np.arange(len(times)), np.flatnonzero(np.diff(times) > MAX_GAP) + 1)


def fit_trajectory(observations, height):
    by_time = defaultdict(list)
    for sample in observations:
        by_time[sample.time].append(sample)
    times = np.array(sorted(by_time))
    centers = np.array([np.median([s.position for s in by_time[t]], axis=0) for t in times])
    residuals, fitted = [], []
    for run in contiguous_runs(times):
        if len(run) < 3:
            continue
        t, points = times[run], centers[run]
        keep = np.ones(len(run), dtype=bool)
        for i in range(1, len(t) - 1):
            ratio = (t[i] - t[i - 1]) / (t[i + 1] - t[i - 1])
            expected = points[i - 1] * (1 - ratio) + points[i + 1] * ratio
            if (
                np.linalg.norm(expected - points[i]) > 1.25 * height
                and np.linalg.norm(points[i + 1] - points[i - 1]) < 1.5 * height
            ):
                keep[i] = False
        t, points = t[keep], points[keep]
        for part in contiguous_runs(t):
            if len(part) < 3:
                continue
            raw = points[part]
            # Uniform time grid for the local polynomial fit. Only gaps within
            # the stated time bound can be bridged by rendering.
            observed = t[part]
            grid = np.arange(round(observed[0] * 8), round(observed[-1] * 8) + 1) / 8
            dense = np.column_stack([np.interp(grid, observed, column) for column in raw.T])
            length = min(7, len(dense) if len(dense) % 2 else len(dense) - 1)
            smooth = savgol_filter(dense, length, 2, axis=0) if length >= 5 else dense
            smoothed = smooth[np.rint((observed - grid[0]) * 8).astype(int)]
            residuals.extend((np.linalg.norm(smoothed - raw, axis=1) / height).tolist())
            fitted.extend(
                {
                    "t": float(time),
                    "position": position.tolist(),
                    "cameras": sorted({s.camera for s in by_time[time]}),
                }
                for time, position in zip(observed, smoothed)
            )
    return fitted, residuals


def held_contact_errors(observations, height):
    """Predict unseen contact estimates using only nearby observed training samples."""
    times = sorted({s.time for s in observations})
    held_times = set(times[2:-1:5])
    if not held_times:
        return []
    samples, _ = fit_trajectory([s for s in observations if s.time not in held_times], height)
    if len(samples) < 2:
        return []
    support = np.array([s["t"] for s in samples])
    positions = np.array([s["position"] for s in samples])
    errors = []
    for time in sorted(held_times):
        i = int(np.searchsorted(support, time))
        if i == 0 or i == len(support) or support[i] - support[i - 1] > MAX_GAP:
            continue
        weight = (time - support[i - 1]) / (support[i] - support[i - 1])
        predicted = positions[i - 1] * (1 - weight) + positions[i] * weight
        actual = np.median([s.position for s in observations if s.time == time], axis=0)
        errors.append(float(np.linalg.norm(actual - predicted)))
    return errors
