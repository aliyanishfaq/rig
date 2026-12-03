"""Place the visible recording vehicle on the same calibrated rig trajectory.

Camera optical centers are not the car body's center. The fixed body offset is
an explicit mount prior; the physical motion comes from C2W @ inverse(mount).
Input poses have already received Rig's common world-origin translation.
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from rig_pipeline.reconstruction.generative_street.publish_moving import CAMERAS


def _rigid_pose(value, label):
    pose = np.asarray(value, dtype=float)
    if (pose.shape != (4, 4) or not np.isfinite(pose).all()
            or not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-7, rtol=0)):
        raise ValueError(f'{label} must be a finite affine 4 by 4 pose')
    rotation = pose[:3, :3]
    if (not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6, rtol=0)
            or not np.isclose(np.linalg.det(rotation), 1, atol=1e-6, rtol=0)):
        raise ValueError(f'{label} must have a proper rigid rotation')
    return pose


def trajectory(calibration, body_offset=(-.55, 0., 0.)):
    cameras = calibration['cameras']
    if set(cameras) != set(CAMERAS):
        raise ValueError('Ego placement requires all six calibrated camera mounts')
    reference = cameras['front']
    times = np.array([frame['t'] for frame in reference['frames']], dtype=float)
    if len(times) < 2 or not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise ValueError('Ego trajectory requires increasing synchronized playback times')
    physical = None
    for name, camera in cameras.items():
        other_times = np.array([frame['t'] for frame in camera['frames']], dtype=float)
        if other_times.shape != times.shape or not np.allclose(other_times, times, atol=1e-9, rtol=0):
            raise ValueError('Use synchronized render calibration, not asynchronous photo exposures')
        inverse_mount = np.linalg.inv(_rigid_pose(camera['mount'], f'{name}.mount'))
        recovered = np.array([_rigid_pose(frame['c2w'], f'{name}.c2w') @ inverse_mount
                              for frame in camera['frames']])
        if physical is None:
            physical = recovered
        elif not np.allclose(recovered, physical, atol=1e-6, rtol=0):
            raise ValueError(f'{name} does not recover the same physical rig motion')
    offset = np.asarray(body_offset, dtype=float)
    if offset.shape != (3,) or not np.isfinite(offset).all():
        raise ValueError('Body offset must be a finite metric three-vector')
    positions = physical[:, :3, 3] + np.einsum('nij,j->ni', physical[:, :3, :3], offset)
    yaw = np.arctan2(physical[:, 1, 0], physical[:, 0, 0])
    return [{'t': float(t), 'position': p.tolist(), 'yaw': float(a)}
            for t, p, a in zip(times, positions, yaw)]


def export(calibration_file, asset, output, body_offset=(-.55, 0., 0.), dimensions=(4.72, 1.85, 1.44)):
    calibration_file, asset, output = map(Path, (calibration_file, asset, output))
    if output.exists():
        raise FileExistsError(output)
    if not asset.is_file():
        raise FileNotFoundError(asset)
    calibration = json.loads(calibration_file.read_text())
    samples = trajectory(calibration, body_offset)
    actor = {'id': 'ego-tesla', 'kind': 'glb' if asset.suffix.lower() == '.glb' else 'splat',
             'file': str(asset.resolve()), 'dimensions_m': list(dimensions),
             'assetYaw': 0, 'maxGap': .3, 'samples': samples}
    output.mkdir(parents=True)
    (output / 'actor.json').write_text(json.dumps(actor, indent=2) + '\n')
    distance = float(np.linalg.norm(np.diff([s['position'] for s in samples], axis=0), axis=1).sum())
    receipt = {'calibration': str(calibration_file.resolve()),
               'calibration_sha256': hashlib.sha256(calibration_file.read_bytes()).hexdigest(),
               'asset_sha256': hashlib.sha256(asset.read_bytes()).hexdigest(),
               'samples': len(samples), 'travel_m': distance,
               'body_center_in_physical_rig_m': list(body_offset),
               'body_offset_basis': 'Approximate horizontal body-center registration relative to the ground-level physical rig origin beneath the front camera; motion is recorded, body offset is a fixed prior.',
               'pose_basis': 'Already-centered calibrated C2W multiplied by inverse fixed camera mount. All six streams agree. No additional origin subtraction.',
               'appearance_basis': 'A complete Model 3 exterior asset; the recording car is not observed from outside in its own six-camera footage.'}
    (output / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    return actor


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('calibration', type=Path)
    parser.add_argument('asset', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--body-offset', nargs=3, type=float, default=(-.55, 0., 0.))
    parser.add_argument('--dimensions', nargs=3, type=float, default=(4.72, 1.85, 1.44))
    args = parser.parse_args()
    export(args.calibration, args.asset, args.output, args.body_offset, args.dimensions)
