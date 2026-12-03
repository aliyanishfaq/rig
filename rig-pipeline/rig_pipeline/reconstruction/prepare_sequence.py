"""Create a reproducible six-camera pilot with real frame timestamps and provenance."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
from rig_pipeline.reconstruction.sequence import ROOT, select_segment, timestamp, nearest_sample, probe_frames


def extract_camera(camera, clip, origin, duration, fps, width, destination):
    source = Path(clip['output'])
    before = source.stat()
    times = probe_frames(source)
    clip_start = timestamp(clip['capture_start_utc'])
    targets = [origin + i/fps for i in range(round(duration*fps))]
    selected = [nearest_sample(times, target-clip_start) for target in targets]
    if len(set(selected)) != len(selected):
        raise ValueError(f'Duplicate source frames for {camera}')
    samples = []
    folder = destination/'images'/camera
    folder.mkdir(parents=True)
    # FFmpeg's expression parser has a depth limit. Group long selections so
    # the left-associative addition stays shallow for full-length sequences.
    terms = [f'eq(n,{index})' for index in selected]
    expression = '+'.join('(' + '+'.join(terms[i:i+16]) + ')' for i in range(0, len(terms), 16))
    result = subprocess.run(['ffmpeg','-hide_banner','-loglevel','warning','-xerror','-i',str(source),
        '-vf',f"select='{expression}',scale={width}:-2",'-fps_mode','vfr','-q:v','2','-start_number','0',
        str(folder/'%06d.jpg')],capture_output=True,text=True)
    if result.returncode:
        raise RuntimeError(f'Decoding failed for {camera}: {result.stderr[-2000:]}')
    images = sorted(folder.glob('*.jpg'))
    if len(images) != len(selected):
        raise ValueError(f'Expected {len(selected)} {camera} frames, got {len(images)}')
    for sample_id,(frame_index,target,image) in enumerate(zip(selected,targets,images)):
        actual = clip_start+times[frame_index]
        if abs(actual-target) > 0.04:
            raise ValueError(f'{camera} timing gap exceeds 40 ms at sample {sample_id}')
        samples.append({'sample_id':sample_id,'time_seconds':target-origin,
            'source_frame_index':frame_index,'source_pts_seconds':times[frame_index],
            'nominal_capture_unix_seconds':actual,'nominal_sampling_error_seconds':actual-target,
            'image':str(image.relative_to(destination)),'sha256':hashlib.sha256(image.read_bytes()).hexdigest()})
    after = source.stat()
    if (before.st_size,before.st_mtime_ns) != (after.st_size,after.st_mtime_ns):
        raise RuntimeError('Source video changed during extraction')
    return camera, {'clip_id':clip['id'],'source_relative_to_repo':os.path.relpath(source, ROOT),
        'camera_label_basis':clip['camera_basis'],'source_group':clip['group'],
        'capture_start_utc':clip['capture_start_utc'],'source_size':before.st_size,
        'source_mtime_ns':before.st_mtime_ns,'decode_warnings':result.stderr,'samples':samples}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--segment',required=True)
    parser.add_argument('--allow-partial',action='store_true',help='Allow incomplete camera sets for calibration only')
    parser.add_argument('--offset',type=float,default=4)
    parser.add_argument('--duration',type=float,default=12)
    parser.add_argument('--fps',type=float,default=5)
    parser.add_argument('--width',type=int,default=960)
    parser.add_argument('--name',default='dynamic-pilot-001')
    args = parser.parse_args()
    if not 0 < args.duration <= 30 or not 0 < args.fps <= 10 or args.offset < 0 or not 256 <= args.width <= 1920:
        raise ValueError('Pilot bounds: 0–30 seconds, 0–10 fps, 256–1920 pixels')
    if Path(args.name).name != args.name or args.name in {'.','..'}:
        raise ValueError('Pilot name must be a single directory name')
    event,segment,clips = select_segment(args.segment, allow_partial=args.allow_partial)
    prepare(event, segment, clips, args.offset, args.duration, args.fps, args.width,
            ROOT/'data/reconstruction'/args.name)


def prepare(event, segment, clips, offset, duration, fps, width, destination):
    origin = max(timestamp(c['capture_start_utc']) for c in clips.values())+offset
    if any(origin+duration > timestamp(c['capture_start_utc'])+c['duration_seconds'] for c in clips.values()):
        raise ValueError('Requested interval is not covered by every camera')
    destination.mkdir(parents=True,exist_ok=False)
    manifest = {'schema_version':1,'status':'extracting','event_id':event['id'],'segment_id':segment['id'],
        'missing_cameras':segment['missing_cameras'],'origin_unix_seconds':origin,'duration_seconds':duration,'sample_rate':fps,
        'synchronization':'nominal metadata + actual frame PTS; inter-camera exposure offsets not yet calibrated',
        'calibration_status':'unknown_intrinsics_extrinsics_and_trajectory','cameras':{}}
    manifest_path = destination/'sequence.json'
    manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(extract_camera,camera,clip,origin,duration,fps,width,destination)
                       for camera,clip in clips.items()]
            for future in futures:
                camera,result = future.result();manifest['cameras'][camera]=result
                print(f"{camera}: {len(result['samples'])} frames",flush=True)
        manifest['status']='frames_ready_calibration_pending'
    except Exception as error:
        manifest['status']='failed';manifest['error']=str(error)
        raise
    finally:
        manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
    print(destination,flush=True)


if __name__ == '__main__':
    main()
