"""Geometrically verify learned matches in a separate, CPU-only COLMAP process."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import numpy as np
import pycolmap
from geometry_metrics import match_connectivity, rig_consistency, saved_sparse_components


def export_sparse_models(output):
    """Emit point clouds and metrics keyed by the same IDs as the saved models."""
    summaries = []
    for component_id, model in saved_sparse_components(output / 'sparse'):
        cameras = Counter(model.images[i].name.split('/')[0] for i in model.reg_image_ids())
        summaries.append({
            'id': component_id, 'images': model.num_reg_images(), 'points': model.num_points3D(),
            'cameras': dict(cameras), 'error': model.compute_mean_reprojection_error(),
            'rig_consistency': rig_consistency(model),
        })
        model.export_PLY(str(output / f'model-{component_id}.ply'))
    return summaries


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    args = parser.parse_args()
    source = args.sequence/'learned-matches'
    matches = json.loads((source/'report.json').read_text())
    if matches['status'] != 'ready_for_geometric_verification':
        raise ValueError('Learned matching is incomplete')
    output = args.sequence/'learned-geometry'
    output.mkdir(exist_ok=False)
    database_path = output/'database.db'
    shutil.copy2(args.sequence/'geometry-probe/database.db', database_path)
    database = pycolmap.Database(str(database_path))
    database.clear_keypoints()
    database.clear_descriptors()
    database.clear_matches()
    database.clear_two_view_geometries()
    images = {image.name:image.image_id for image in database.read_all_images()}
    names = [str(Path(frame['image']).relative_to('images')) for frame in matches['frames']]
    for index, name in enumerate(names):
        data = np.load(source/'features'/f'{index:04d}.npz')
        # COLMAP image coordinates place the first pixel center at (0.5, 0.5).
        database.write_keypoints(images[name], data['keypoints'].astype(np.float32)+0.5)
    pairs = []
    for path in sorted((source/'matches').glob('*.npy')):
        first, second = map(int, path.stem.split('-'))
        database.write_matches(images[names[first]], images[names[second]], np.load(path))
        pairs.append(names[first]+' '+names[second])
    database.close()
    pair_path = output/'pairs.txt'
    pair_path.write_text('\n'.join(pairs)+'\n')
    pycolmap.verify_matches(str(database_path), str(pair_path))
    options = pycolmap.IncrementalPipelineOptions()
    options.num_threads = 8
    options.max_num_models = 8
    sparse_dir = output/'sparse'
    model_count = len(pycolmap.incremental_mapping(str(database_path), str(args.sequence/'images'), str(sparse_dir), options=options))
    report = {'status':'diagnostic_not_calibration', 'cross_camera_matches':match_connectivity(database_path), 'models':export_sparse_models(output)}
    if len(report['models']) != model_count:
        raise ValueError('Persisted sparse component count disagrees with the mapping result')
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
