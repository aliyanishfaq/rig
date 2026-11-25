"""Test whether a constant clock offset explains sparse rig drift.

This is a sensitivity diagnostic. Pose/lens errors can mimic clock offsets; the
best fit is not automatically adopted as a timestamp correction.
"""
import argparse
import json
from pathlib import Path
import numpy as np
import pycolmap


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    parser.add_argument('--source',default='geometry-probe')
    parser.add_argument('--start',type=float,default=2)
    parser.add_argument('--end',type=float,default=27)
    args = parser.parse_args()
    sequence = json.loads((args.sequence/'sequence.json').read_text())
    model = pycolmap.Reconstruction(args.sequence/args.source/'sparse/0')
    times = {str(Path(frame['image']).relative_to('images')): frame['time_seconds']
             for camera in sequence['cameras'].values() for frame in camera['samples']}
    front = sorted((image for image in model.images.values() if image.name.startswith('front/')), key=lambda image: times[image.name])
    front_times = np.array([times[image.name] for image in front])
    world_from_front = [image.cam_from_world().inverse() for image in front]
    positions = np.array([pose.translation for pose in world_from_front])
    report = {'status': 'sensitivity_only_do_not_apply_offsets', 'cameras': {}}
    for camera in sequence['cameras']:
        if camera == 'front':
            continue
        views = [image for image in model.images.values() if image.name.startswith(camera+'/')
                 and max(args.start,front_times.min()+2) <= times[image.name] <= min(args.end,front_times.max()-2)]
        if len(views) < 5:
            report['cameras'][camera] = {'registered_samples': len(views), 'status': 'insufficient_overlap'}
            continue
        evaluations = []
        for offset in np.linspace(-2, 2, 81):
            query = np.array([times[image.name] + offset for image in views])
            translations = np.column_stack([np.interp(query, front_times, positions[:, axis]) for axis in range(3)])
            relative = np.array([image.cam_from_world().rotation.matrix() @ translation + image.cam_from_world().translation
                                for image, translation in zip(views, translations)])
            residual = float(np.median(np.linalg.norm(relative-np.median(relative, axis=0), axis=1)))
            evaluations.append((float(offset), residual))
        best = min(evaluations, key=lambda entry: entry[1])
        zero = evaluations[40][1]
        report['cameras'][camera] = {'registered_samples': len(views), 'best_front_time_offset_seconds': best[0],
            'zero_offset_translation_scatter': zero, 'best_translation_scatter': best[1],
            'relative_scatter_reduction': 1-best[1]/max(zero, 1e-10), 'search_boundary': abs(best[0]) == 2}
    (args.sequence/args.source/'timing-diagnostic.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
