"""Check joint depth predictions against independently matched static image features."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sqlite3
import numpy as np
from PIL import Image


def reproject_pixels(points, depths, intrinsic_a, intrinsic_b, pose_a, pose_b):
    """Project pixels with camera-Z depth using world-to-camera transforms."""
    pixels = np.column_stack((points, np.ones(len(points))))
    camera_points = (pixels @ np.linalg.inv(intrinsic_a).T) * depths[:, None]
    transform = pose_b @ np.linalg.inv(pose_a)
    projected = camera_points @ transform[:3, :3].T + transform[:3, 3]
    positive = projected[:, 2] > 1e-6
    homogeneous = projected @ intrinsic_b.T
    with np.errstate(divide='ignore', invalid='ignore'):
        pixels_b = homogeneous[:, :2] / homogeneous[:, 2:]
    return pixels_b, positive


def check_predictions(sequence, prediction_directory):
    prediction = np.load(prediction_directory / 'prediction.npz')
    report = json.loads((prediction_directory / 'report.json').read_text())
    frames = report['frames']
    indices = {str(Path(frame['image']).relative_to('images')): index for index, frame in enumerate(frames)}
    depth = prediction['depth']
    intrinsics = prediction['intrinsics']
    poses = np.tile(np.eye(4), (len(frames), 1, 1))
    poses[:, :3] = prediction['extrinsics']
    height, width = depth.shape[1:]
    connection = sqlite3.connect(sequence / 'geometry-probe/database.db')
    images = dict(connection.execute('SELECT image_id, name FROM images'))
    keypoints = {key: np.frombuffer(data, dtype=np.float32).reshape(rows, columns)[:, :2].copy()
                 for key, rows, columns, data in connection.execute('SELECT image_id, rows, cols, data FROM keypoints')}
    for key, points in keypoints.items():
        with Image.open(sequence / 'images' / images[key]) as image:
            points *= [width/image.width, height/image.height]
    errors = defaultdict(list)
    counts = defaultdict(int)
    for pair_id, rows, data in connection.execute('SELECT pair_id, rows, data FROM two_view_geometries WHERE rows >= 15'):
        first, second = divmod(pair_id, 2147483647)
        if images[first] not in indices or images[second] not in indices:
            continue
        a, b = indices[images[first]], indices[images[second]]
        matches = np.frombuffer(data, dtype=np.uint32).reshape(rows, 2)
        points_a, points_b = keypoints[first][matches[:, 0]], keypoints[second][matches[:, 1]]
        x = np.clip(np.rint(points_a[:, 0]).astype(int), 0, width-1)
        y = np.clip(np.rint(points_a[:, 1]).astype(int), 0, height-1)
        predicted_pixels, positive = reproject_pixels(points_a, depth[a,y,x], intrinsics[a], intrinsics[b], poses[a], poses[b])
        distances = np.linalg.norm(predicted_pixels-points_b, axis=1)
        camera_a, camera_b = frames[a]['camera'], frames[b]['camera']
        group = 'cross_camera' if camera_a != camera_b else 'temporal_same_camera'
        errors[group].extend(distances[positive].tolist())
        counts[group] += int((~positive).sum())
    connection.close()
    summary = {'status': 'diagnostic_not_calibration', 'image_width': width, 'image_height': height,
               'static_match_reprojection': {}, 'relative_pose_dispersion': {}}
    for group, values in errors.items():
        summary['static_match_reprojection'][group] = {'matches': len(values), 'behind_camera': counts[group],
            'median_pixels': float(np.median(values)), 'p90_pixels': float(np.percentile(values, 90)),
            'fraction_within_3_pixels': float(np.mean(np.array(values) <= 3))}
    reference = {frame['sample_id']: index for index, frame in enumerate(frames) if frame['camera'] == 'front'}
    for camera in sorted({frame['camera'] for frame in frames} - {'front'}):
        relative = [poses[index] @ np.linalg.inv(poses[reference[frame['sample_id']]])
                    for index, frame in enumerate(frames) if frame['camera'] == camera]
        rotations = np.array([pose[:3, :3] for pose in relative])
        traces = np.einsum('ij,nij->n', rotations[0], rotations)
        angles = np.degrees(np.arccos(np.clip((traces-1)/2, -1, 1)))
        translations = np.array([pose[:3, 3] for pose in relative])
        baseline = np.median(translations, axis=0)
        summary['relative_pose_dispersion'][camera] = {
            'maximum_rotation_change_degrees': float(angles.max()),
            'maximum_translation_deviation_over_baseline': float(np.linalg.norm(translations-baseline, axis=1).max()/max(np.linalg.norm(baseline), 1e-10))}
    (prediction_directory / 'validation.json').write_text(json.dumps(summary, indent=2)+'\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    parser.add_argument('prediction', type=Path)
    args = parser.parse_args()
    print(json.dumps(check_predictions(args.sequence, args.prediction), indent=2))
