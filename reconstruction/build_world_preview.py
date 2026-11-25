"""Export an explicitly provisional shared scene with frame-based actor geometry.

The rigid camera estimate failed strict calibration checks. This diagnostic keeps
that result visible in metadata; it is not an accepted reconstruction or metric model.
"""
import argparse
import json
from pathlib import Path
import numpy as np
from PIL import Image
import pycolmap
from depth_alignment import fit_inverse_depth, evaluate_depth
from world_points import color_points, fuse_static, write_points, camera_pose


def build_view(sequence, frame, image, model, transform, translation):
    folder = sequence/'depth-preview'
    q = np.fromfile(folder/frame['depth'],dtype='<f4').reshape(frame['height'],frame['width'])
    rgb = np.asarray(Image.open(folder/frame['image']).convert('RGB'))
    label_path = sequence/'world-semantics/labels'/image.name
    labels = np.asarray(Image.open(str(label_path)+'.png').resize((frame['width'],frame['height']),Image.Resampling.NEAREST))
    camera = model.cameras[image.camera_id]
    sparse_q, sparse_z = [], []
    for point in image.points2D:
        if not point.has_point3D():
            continue
        pixel = np.rint((point.xy-.5)*[frame['width']/camera.width,frame['height']/camera.height]).astype(int)
        x,y = np.clip(pixel,[0,0],[frame['width']-1,frame['height']-1])
        if labels[y,x] >= 10:
            continue
        camera_point = image.cam_from_world()*model.points3D[point.point3D_id].xyz
        sparse_q.append(q[y,x]); sparse_z.append(camera_point[2])
    fit = fit_inverse_depth(np.array(sparse_q),np.array(sparse_z))
    depth = evaluate_depth(q,fit)
    y,x = np.mgrid[0:frame['height']:2,0:frame['width']:2]
    pixels = np.column_stack(((x.ravel()+.5)*camera.width/frame['width'],(y.ravel()+.5)*camera.height/frame['height']))
    rays = camera.cam_from_img(pixels)
    z = depth[y,x].ravel()
    camera_points = np.column_stack((rays,np.ones(len(rays))))*z[:,None]
    world_from_camera = image.cam_from_world().inverse()
    world = np.einsum('ij,nj->ni',world_from_camera.rotation.matrix(),camera_points) + world_from_camera.translation
    classes = labels[y,x].ravel()
    colors = rgb[y,x].reshape(-1,3)
    valid = np.isfinite(world).all(axis=1) & (z>fit['minimum_depth']) & (z<fit['maximum_depth'])
    # Exclude visible vehicle-body borders from both the background and actor layers.
    border = (x.ravel()>frame['width']*.05) & (x.ravel()<frame['width']*.95) & (y.ravel()<frame['height']*.85)
    static = valid & border & (classes<10)
    actors = valid & border & (classes>=11)
    return color_points(world[static],colors[static],transform,translation), color_points(world[actors],colors[actors],transform,translation), fit



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence',type=Path)
    parser.add_argument('--name',default='world-preview')
    args = parser.parse_args()
    model_dir = args.sequence/'rig-opencv'
    calibration = json.loads((model_dir/'report.json').read_text())
    model = pycolmap.Reconstruction(model_dir/'model')
    depth = json.loads((args.sequence/'depth-preview/manifest.json').read_text())
    if Path(args.name).name != args.name or args.name in {'.','..'}:
        raise ValueError('Output name must be a directory name')
    output = args.sequence/args.name
    output.mkdir(exist_ok=False); (output/'frames').mkdir(); (output/'rgb').mkdir()
    names = {image.name:image for image in model.images.values()}
    reference = min((image for image in model.images.values() if image.name.startswith('front/')),key=lambda image:image.name)
    flip = np.diag([1,-1,-1])
    transform = flip@reference.cam_from_world().rotation.matrix()
    translation = flip@reference.cam_from_world().translation
    samples = sorted(set(Path(image.name).stem for image in model.images.values()))
    frames, static_clouds, failures = [], [], []
    for stem in samples:
        actors, views, poses, fits = [], {}, {}, {}
        for camera, details in depth['cameras'].items():
            name = camera+'/'+stem+'.jpg'
            image = names.get(name)
            if image is None:
                continue
            frame = next(item for item in details['frames'] if item['sample_id']==int(stem))
            rgb_path = output/'rgb'/camera
            rgb_path.mkdir(exist_ok=True)
            Image.open(args.sequence/'depth-preview'/frame['image']).save(rgb_path/(stem+'.jpg'))
            views[camera]='rgb/'+name
            poses[camera] = camera_pose(image,transform,translation)
            try:
                static, actor, fit = build_view(args.sequence,frame,image,model,transform,translation)
            except ValueError as error:
                failures.append({'frame':stem,'camera':camera,'error':str(error)})
                continue
            static_clouds.append(static); actors.append(actor); fits[camera]=fit
        cloud = np.concatenate(actors) if actors else np.empty((0,6),dtype='<f4')
        cloud_path = 'frames/'+stem+'.bin'
        count = write_points(output/cloud_path,cloud)
        frames.append({'sample_id':int(stem),'time_seconds':frame['time_seconds']-calibration['window_seconds'][0],
            'cloud':cloud_path,'point_count':count,'source_images':views,'camera_poses':poses,'depth_fits':fits})
    background = fuse_static(static_clouds)
    write_points(output/'background.bin',background)
    landmarks = color_points(np.array([point.xyz for point in model.points3D.values()]),
        np.array([point.color for point in model.points3D.values()]),transform,translation)
    write_points(output/'landmarks.bin',landmarks)
    manifest = {'schema_version':1,'status':'provisional_calibration_check_failed','frames':frames,
        'sample_rate':1,'duration_seconds':frames[-1]['time_seconds'],'background_points':len(background),
        'landmark_points':len(landmarks),'background':'background.bin','landmarks':'landmarks.bin',
        'point_format':'little_endian_float32_xyz_linear_rgb','units':'arbitrary_display_units',
        'calibration_status':calibration['status'],'calibration_holdout':calibration['after_holdout'],
        'depth_fit_failures':failures,'actor_representation':'independent_per_frame_colored_points_no_object_tracks',
        'limitations':['Calibration checks still fail; views can remain misaligned.',
            'Moving geometry is approximate learned depth; no persistent object identities or hidden surfaces.',
            '1 Hz samples can jump; scale and dimensions are not measured.',
            'Static voxels require two source images; holes remain where support is missing.',
            'This is a diagnostic preview, not a validated reconstruction.']}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps({'frames':len(frames),'background_points':len(background),'failed_views':len(failures),
        'actor_points':[frame['point_count'] for frame in frames]},indent=2))


if __name__=='__main__':
    main()
