"""Join concurrent image tracks only when appearance and road positions agree."""

from itertools import combinations

import numpy as np
from PIL import Image
from scipy.spatial.distance import jensenshannon

from .observations import mask_region


def color_signature(track):
    histograms = []
    indices = np.linspace(0, len(track) - 1, min(len(track), 5)).astype(int)
    for index in indices:
        sample = track[index]
        mask, low = mask_region(sample.polygon, sample.size)
        with Image.open(sample.image) as source:
            bounds = tuple(low) + tuple(low + np.array(mask.shape[::-1]))
            values = np.asarray(source.convert("RGB").crop(bounds))[mask].astype(np.float32)
        # Low-frequency intensity and chroma remain informative for grey, white and dark cars.
        colors = np.column_stack(
            (
                values.mean(axis=1),
                values[:, 0] - values[:, 1] + 128,
                values[:, 2] - values[:, 1] + 128,
            )
        )
        hist = np.histogramdd(colors, bins=(8, 5, 5), range=((0, 256), (0, 256), (0, 256)))[
            0
        ].ravel()
        histograms.append(hist / max(hist.sum(), 1))
    return np.mean(histograms, axis=0) + 1e-10


def compatible_pairs(tracks, height):
    bins = {key: {sample.time: sample for sample in track} for key, track in tracks.items()}
    candidates = []
    signatures = {}
    for first, second in combinations(tracks, 2):
        a, b = tracks[first][0], tracks[second][0]
        if a.camera == b.camera:
            continue
        shared = sorted(bins[first].keys() & bins[second].keys())
        if len(shared) < 5 or shared[-1] - shared[0] < 0.5:
            continue
        distances = (
            np.array(
                [np.linalg.norm(bins[first][t].position - bins[second][t].position) for t in shared]
            )
            / height
        )
        median = float(np.median(distances))
        if median > 1.1 or np.quantile(distances, 0.8) > 1.8:
            continue
        for key in (first, second):
            if key not in signatures:
                signatures[key] = color_signature(tracks[key])
        appearance = float(jensenshannon(signatures[first], signatures[second]))
        if appearance > 0.42:
            continue
        candidates.append(
            (median + 0.8 * appearance, first, second, len(shared), median, appearance)
        )
    return sorted(candidates)


def group_tracks(tracks, height):
    candidates = compatible_pairs(tracks, height)
    groups = {key: {key} for key in tracks}
    accepted = []
    for cost, a, b, count, distance, appearance in candidates:
        # Reject close competing matches for either source when the candidates
        # are concurrent. Competing nonoverlapping fragments remain eligible.
        conflict = False
        for alt_cost, first, second, *_ in candidates:
            if (first, second) == (a, b) or alt_cost > cost + 0.25:
                continue
            common = {a, b} & {first, second}
            if len(common) != 1:
                continue
            left, right = tuple(({a, b} | {first, second}) - common)
            if tracks[left][0].camera == tracks[right][0].camera:
                overlap = min(tracks[left][-1].time, tracks[right][-1].time) - max(
                    tracks[left][0].time, tracks[right][0].time
                )
                conflict |= overlap > 0
        if conflict or groups[a] == groups[b]:
            continue
        combined = groups[a] | groups[b]
        for first, second in combinations(combined, 2):
            left, right = tracks[first], tracks[second]
            if left[0].camera == right[0].camera:
                conflict |= min(left[-1].time, right[-1].time) >= max(left[0].time, right[0].time)
        if not conflict:
            for key in combined:
                groups[key] = combined
            accepted.append(
                {
                    "sources": [a, b],
                    "simultaneous_samples": count,
                    "median_separation_camera_heights": distance,
                    "appearance_distance": appearance,
                }
            )
    return sorted({tuple(sorted(group)) for group in groups.values()}), accepted
