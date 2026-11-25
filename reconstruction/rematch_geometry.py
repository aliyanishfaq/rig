"""Test broader verified matches and lens models without repeating image extraction."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import pycolmap
from geometry_metrics import match_connectivity, rig_consistency


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    parser.add_argument('--name', default='guided-fisheye')
    parser.add_argument('--reuse-matches', type=Path)
    args = parser.parse_args()
    if Path(args.name).name != args.name or args.name in {'.', '..'}:
        raise ValueError('Output name must be a directory name')
    output = args.sequence / args.name
    output.mkdir(exist_ok=False)
    database_path = output / 'database.db'
    shutil.copy2(args.reuse_matches or args.sequence/'geometry-probe/database.db', database_path)
    database = pycolmap.Database(str(database_path))
    if args.reuse_matches:
        original = pycolmap.Database(str(args.sequence/'geometry-probe/database.db'))
        for camera in original.read_all_cameras():
            database.update_camera(camera)
        original.close()
        database.close()
    else:
        for camera in database.read_all_cameras():
            focal = camera.width * (0.35 if camera.model == pycolmap.CameraModelId.OPENCV_FISHEYE else 0.8)
            updated = pycolmap.Camera.create(camera.camera_id, pycolmap.CameraModelId.OPENCV_FISHEYE,
                                            focal, camera.width, camera.height)
            database.update_camera(updated)
        database.clear_matches()
        database.clear_two_view_geometries()
        database.close()
        pycolmap.match_exhaustive(str(database_path), sift_options={
            'num_threads': 8, 'use_gpu': False, 'max_ratio': 0.9, 'guided_matching': True}, device=pycolmap.Device.cpu)
    options = pycolmap.IncrementalPipelineOptions()
    options.num_threads = 8
    options.max_num_models = 3
    models = pycolmap.incremental_mapping(str(database_path), str(args.sequence/'images'), str(output/'sparse'), options=options)
    report = {'status': 'diagnostic_not_calibration', 'settings': {'lens': 'original_mixed' if args.reuse_matches else 'OPENCV_FISHEYE', 'max_ratio': .9, 'guided_matching': True},
              'cross_camera_matches': match_connectivity(database_path), 'models': []}
    for key, model in models.items():
        report['models'].append({'id': key, 'images': model.num_reg_images(), 'points': model.num_points3D(),
            'cameras': dict(Counter(image.name.split('/')[0] for image in model.images.values())),
            'error': model.compute_mean_reprojection_error(), 'rig_consistency': rig_consistency(model)})
        model.export_PLY(str(output/f'model-{key}.ply'))
    (output/'report.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
