"""Report camera connectivity and rigid-rig consistency without assuming calibration."""
from collections import defaultdict
import sqlite3
import numpy as np


def saved_sparse_components(sparse_dir):
    """Use COLMAP's persisted IDs, which may differ from the incremental mapper's keys."""
    import pycolmap

    for path in sorted(sparse_dir.glob('*')):
        if path.is_dir():
            yield int(path.name), pycolmap.Reconstruction(path)


def match_connectivity(database):
    with sqlite3.connect(database) as connection:
        names = dict(connection.execute('SELECT image_id, name FROM images'))
        rows = connection.execute('SELECT pair_id, rows FROM two_view_geometries WHERE rows >= 15').fetchall()
    pairs = defaultdict(list)
    for pair_id, count in rows:
        first, second = divmod(pair_id, 2147483647)
        cameras = sorted((names[first].split('/')[0], names[second].split('/')[0]))
        if cameras[0] != cameras[1]:
            pairs[tuple(cameras)].append(count)
    return [{'cameras': list(pair), 'matched_pairs': len(counts), 'maximum_inliers': max(counts),
             'median_inliers': float(np.median(counts))} for pair, counts in sorted(pairs.items())]


def rig_consistency(model, reference='front'):
    images = defaultdict(dict)
    for image in model.images.values():
        camera, frame = image.name.split('/')
        images[camera][frame] = image
    report = {}
    reference_frames = images.get(reference, {})
    for camera, frames in images.items():
        if camera == reference:
            continue
        transforms = []
        for frame in sorted(frames.keys() & reference_frames.keys()):
            relative = frames[frame].cam_from_world() * reference_frames[frame].cam_from_world().inverse()
            transforms.append(relative)
        if not transforms:
            report[camera] = {'shared_frames': 0}
            continue
        rotations = np.array([pose.rotation.matrix() for pose in transforms])
        translations = np.array([pose.translation for pose in transforms])
        # Medoid makes the dispersion robust to an isolated catastrophically wrong pose.
        distances = np.empty((len(rotations), len(rotations)))
        for i, rotation in enumerate(rotations):
            traces = np.einsum('ij,nij->n', rotation, rotations)
            distances[i] = np.degrees(np.arccos(np.clip((traces - 1) / 2, -1, 1)))
        medoid = int(np.argmin(np.median(distances, axis=1)))
        center = np.median(translations, axis=0)
        baseline = float(np.linalg.norm(center))
        report[camera] = {'shared_frames': len(transforms),
            'median_rotation_deviation_degrees': float(np.median(distances[medoid])),
            'p90_rotation_deviation_degrees': float(np.percentile(distances[medoid], 90)),
            'median_baseline_arbitrary_units': baseline,
            'p90_translation_deviation_over_baseline': float(np.percentile(np.linalg.norm(translations-center, axis=1), 90) / max(baseline, 1e-10))}
    return report
