"""Measure whether the pilot's camera views form a shared sparse reconstruction.

This is an initialization diagnostic, not a dynamic reconstruction or a calibrated rig.
Optional semantic masks reduce actor contamination; poses still require validation.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import time
import pycolmap
from geometry_metrics import match_connectivity, rig_consistency


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence',type=Path)
    parser.add_argument('--stride',type=int,default=5)
    parser.add_argument('--name',default='geometry-probe')
    parser.add_argument('--masked',action='store_true')
    parser.add_argument('--features',type=int,default=4096)
    parser.add_argument('--width',type=int,default=960)
    parser.add_argument('--lens',choices=['mixed','SIMPLE_RADIAL','OPENCV_FISHEYE'],default='mixed')
    args = parser.parse_args()
    if args.stride < 1:raise ValueError('Stride must be positive')
    manifest = json.loads((args.sequence/'sequence.json').read_text())
    if Path(args.name).name != args.name or args.name in {'.','..'}:
        raise ValueError('Output name must be one directory name')
    output = args.sequence/args.name
    output.mkdir(exist_ok=False)
    database = output/'database.db'
    started = time.monotonic()
    counts = {}
    for camera,details in manifest['cameras'].items():
        images = [str(Path(s['image']).relative_to('images')) for s in details['samples'][::args.stride]]
        counts[camera] = len(images)
        # The rear lens has obvious fisheye projection. Other lens models are hypotheses.
        model = ('OPENCV_FISHEYE' if camera == 'back' else 'SIMPLE_RADIAL') if args.lens == 'mixed' else args.lens
        reader = {'mask_path':str(args.sequence/'masks')} if args.masked else {}
        if args.masked and any(not (args.sequence/'masks'/(name+'.png')).is_file() for name in images):
            raise ValueError('Missing static feature mask')
        pycolmap.extract_features(str(database),str(args.sequence/'images'),image_names=images,
            camera_mode=pycolmap.CameraMode.SINGLE,camera_model=model,reader_options=reader,
            sift_options={'max_num_features':args.features,'max_image_size':args.width,'num_threads':6,'use_gpu':False},
            device=pycolmap.Device.cpu)
    pycolmap.match_exhaustive(str(database),
        sift_options={'num_threads':8,'use_gpu':False},device=pycolmap.Device.cpu)
    options = pycolmap.IncrementalPipelineOptions()
    options.num_threads=8
    options.min_model_size=5
    options.max_num_models=8
    models = pycolmap.incremental_mapping(str(database),str(args.sequence/'images'),str(output/'sparse'),options=options)
    report = {'status':'diagnostic_only','elapsed_seconds':time.monotonic()-started,'settings':vars(args)|{'sequence':str(args.sequence)},
        'input_frames_per_camera':counts,'cross_camera_matches':match_connectivity(database),'models':[],
        'limitations':['Semantic masks are approximate and do not guarantee all moving objects are removed.' if args.masked else 'Moving objects have not been masked.','Lens models are initial hypotheses.',
        'Metric scale and fixed inter-camera rig transforms are unvalidated.',
        'A low reprojection error does not by itself validate geometry or dynamic motion.']}
    for model_id,model in models.items():
        observed = Counter(image.name.split('/')[0] for image in model.images.values())
        model.export_PLY(str(output/f'model-{model_id}.ply'))
        entry = {'id':model_id,'registered_images':model.num_reg_images(),'points':model.num_points3D(),
            'mean_reprojection_error_pixels':model.compute_mean_reprojection_error(),
            'registered_by_camera':dict(observed),'rig_consistency':rig_consistency(model)}
        report['models'].append(entry)
        print(json.dumps(entry),flush=True)
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    print('Report:',output/'report.json',flush=True)


if __name__=='__main__':main()
