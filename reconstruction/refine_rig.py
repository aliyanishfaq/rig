"""Fit a rigid camera arrangement and test it on withheld image observations."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import pycolmap
from calibration_validation import reserve_observations, evaluate_observations
from geometry_metrics import rig_consistency


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    parser.add_argument('--source', default='learned-geometry')
    parser.add_argument('--name', default='rig-validated-window')
    parser.add_argument('--start', type=float, default=9)
    parser.add_argument('--end', type=float, default=21)
    parser.add_argument('--intrinsics', choices=['fixed','refine','opencv'], default='fixed')
    parser.add_argument('--principal-point',action='store_true',help='Optimize the image center for each lens')
    args = parser.parse_args()
    for name in (args.name, args.source):
        if Path(name).name != name or name in {'.', '..'}:
            raise ValueError('Names must be single directory names')
    if args.end <= args.start:
        raise ValueError('Invalid time window')
    sequence = json.loads((args.sequence/'sequence.json').read_text())
    times = {str(Path(sample['image']).relative_to('images')): sample['time_seconds']
             for camera in sequence['cameras'].values() for sample in camera['samples']}
    source = args.sequence/args.source
    output = args.sequence/args.name
    output.mkdir(exist_ok=False)
    shutil.copy2(source/'database.db', output/'database.db')
    model = pycolmap.Reconstruction(source/'sparse/0')
    for image in list(model.images.values()):
        if not args.start <= times[image.name] <= args.end:
            model.deregister_frame(image.frame_id)
    cropped = output/'cropped'
    cropped.mkdir()
    model.write(cropped)
    model = pycolmap.Reconstruction(cropped)
    counts = dict(Counter(image.name.split('/')[0] for image in model.images.values()))
    if len(counts) != 6 or min(counts.values()) < 5:
        raise ValueError('Window must contain at least five registered images from every camera')
    if args.intrinsics == 'opencv':
        for camera in model.cameras.values():
            if camera.model == pycolmap.CameraModelId.SIMPLE_RADIAL:
                focal, center_x, center_y, radial = camera.params
                camera.model = pycolmap.CameraModelId.OPENCV
                camera.params = [focal, focal, center_x, center_y, radial, 0, 0, 0]
    held_out = reserve_observations(model)
    initial_points = model.num_points3D()
    before = evaluate_observations(model, held_out)
    observed = sorted(counts, key=lambda name:(name!='front',name))
    config = pycolmap.RigConfig()
    config.cameras = [pycolmap.RigConfigCamera({'image_prefix':camera+'/', 'ref_sensor':camera=='front'}) for camera in observed]
    database = pycolmap.Database(str(output/'database.db'))
    pycolmap.apply_rig_config([config], database, model)
    database.close()
    manager = pycolmap.ObservationManager(model)
    removed_negative = manager.filter_observations_with_negative_depth()
    options = pycolmap.BundleAdjustmentOptions()
    options.loss_function_type = pycolmap.LossFunctionType.SOFT_L1
    options.refine_focal_length = args.intrinsics != 'fixed'
    options.refine_extra_params = args.intrinsics != 'fixed'
    options.refine_principal_point = args.principal_point
    options.solver_options.num_threads = 8
    options.solver_options.max_num_iterations = 150
    options.solver_options.max_solver_time_in_seconds = 120
    pycolmap.bundle_adjustment(model, options)
    removed_outliers = manager.filter_all_points3D(4, 1.5)
    pycolmap.bundle_adjustment(model, options)
    model.update_point_3d_errors()
    after = evaluate_observations(model, held_out)
    retained = model.num_points3D()/max(initial_points,1)
    passed = after['reserved_observations'] >= 200 and after['fraction_within_3_pixels'] >= .8 and retained >= .6
    model_path = output/'model'
    model_path.mkdir()
    model.write(model_path)
    model.export_PLY(str(output/'model.ply'))
    report = {'status':'passes_refinement_check' if passed else 'rejected_refinement_check',
        'intrinsics_mode':args.intrinsics, 'refine_principal_point':args.principal_point, 'window_seconds':[args.start,args.end], 'images_by_camera':counts,
        'initial_points':initial_points,'retained_points':model.num_points3D(), 'retained_fraction':retained,
        'removed_negative_observations':removed_negative,'removed_outlier_observations':removed_outliers,
        'mean_training_reprojection_error_pixels':model.compute_mean_reprojection_error(),
        'before_holdout':before,'after_holdout':after,'rig_consistency':rig_consistency(model),
        'metric_scale':False,'note':'Rigid consistency is enforced, not independent evidence. Full-sequence and independent calibration remain unvalidated.'}
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2),flush=True)
    if not passed:
        raise RuntimeError('Rig refinement did not pass the observation-retention and holdout checks')


if __name__ == '__main__':
    main()
