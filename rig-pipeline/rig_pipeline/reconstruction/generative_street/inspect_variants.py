"""Render matched world variants with shared actors and an immutable camera program.

Example (no model calls):
  PYTHONPATH=rig-pipeline python -m rig_pipeline.reconstruction.generative_street.inspect_variants \
    comparison.json inspection --mode full

Contact mode writes categorized still sheets. Full mode additionally writes one
1280x720, 24fps, exact-time chase movie per world. The six rig-camera sheets are
renders, not original photographs; their interpolated camera basis is recorded.
Private copies of the verified pipeline capture scripts run in an owned headless
Chromium process. Neither the interactive browser nor a live job is modified.
"""
from __future__ import annotations

import argparse
import bisect
import functools
import hashlib
import http.server
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time

import numpy as np

from .publish_moving import CAMERAS, prepare, publish


from rig_pipeline.reconstruction.sequence import ROOT


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def save(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    temporary.replace(path)


def actor_pose(actor, t, duration):
    """Match the replay's 3ms boundary policy and reject unsupported track gaps."""
    samples = actor['samples']
    if t < samples[0]['t'] <= .003 and t >= 0:
        t = samples[0]['t']
    if t > samples[-1]['t'] >= duration - .003 and t <= duration:
        t = samples[-1]['t']
    times = [row['t'] for row in samples]
    if t < times[0] or t > times[-1]:
        raise ValueError('The ego trajectory does not cover an inspection time')
    right = bisect.bisect_left(times, t)
    if times[right] == t:
        return np.asarray(samples[right]['position'], float), samples[right].get('yaw', 0.)
    left, latest = samples[right - 1], samples[right]
    gap = latest['t'] - left['t']
    if gap > actor.get('maxGap', .8):
        raise ValueError('The ego trajectory has an unsupported inspection gap')
    fraction = (t - left['t']) / gap
    position = np.asarray(left['position']) + fraction * (np.asarray(latest['position']) - left['position'])
    yaw = left.get('yaw', 0.)
    delta = latest.get('yaw', 0.) - yaw
    return position, yaw + fraction * math.atan2(math.sin(delta), math.cos(delta))


def look_at(position, target):
    """Rig-world camera-to-world with OpenCV right/down/forward columns."""
    forward = np.asarray(target, float) - position
    length = np.linalg.norm(forward)
    if length < 1e-8:
        raise ValueError('Camera eye and target coincide')
    forward /= length
    right = np.cross(forward, [0., 0., 1.])
    if np.linalg.norm(right) < 1e-8:
        raise ValueError('A vertical camera needs an explicit roll convention')
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    pose = np.eye(4)
    pose[:3, :3] = np.stack([right, down, forward], axis=1)
    pose[:3, 3] = position
    return pose.tolist()


def body_camera(actor, t, duration, offset, target=(0, 0, .72)):
    position, yaw = actor_pose(actor, t, duration)
    c, s = math.cos(yaw), math.sin(yaw)
    rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.]])
    eye = position + rotation @ np.asarray(offset)
    return look_at(eye, position + rotation @ np.asarray(target))


def calibrated_camera(camera, t):
    """Interpolate a calibrated pose; never pretend this supplies a source photo."""
    from scipy.spatial.transform import Rotation, Slerp
    frames = camera['frames']
    times = [row['t'] for row in frames]
    nearest = min(range(len(times)), key=lambda i: abs(times[i] - t))
    if t <= times[0] or t >= times[-1]:
        return frames[nearest]['c2w'], {'basis': 'nearest boundary pose', 'nearest_pose_time': times[nearest]}
    right = bisect.bisect_left(times, t)
    if times[right] == t:
        return frames[right]['c2w'], {'basis': 'stored calibrated pose', 'nearest_pose_time': t}
    left = right - 1
    matrices = np.asarray([frames[left]['c2w'], frames[right]['c2w']], float)
    fraction = (t - times[left]) / (times[right] - times[left])
    pose = np.eye(4)
    pose[:3, :3] = Slerp([times[left], times[right]], Rotation.from_matrix(matrices[:, :3, :3]))([t]).as_matrix()[0]
    pose[:3, 3] = matrices[0, :3, 3] + fraction * (matrices[1, :3, 3] - matrices[0, :3, 3])
    return pose.tolist(), {'basis': 'interpolated calibrated trajectory', 'bracket_times': [times[left], times[right]], 'nearest_pose_time': times[nearest]}


def camera_program(data, times, width=1280, height=720, fps=24, movie_camera='chase'):
    duration = data['duration']
    if not times or len(set(times)) != len(times) or any(not math.isfinite(t) or t < 0 or t > duration for t in times):
        raise ValueError('Inspection times must be unique and inside the replay')
    if width < 64 or height < 64 or width % 2 or height % 2 or fps <= 0:
        raise ValueError('Use even image dimensions >=64 and positive fps')
    actor_id = data.get('egoActor') or data.get('followActor')
    actor = next((a for a in data['actors'] if a['id'] == actor_id), None)
    if actor is None:
        raise ValueError('Matched driving inspection requires egoActor or followActor')
    contacts = []
    def add(identifier, category, label, t, offset, **extra):
        contacts.append({'id': identifier, 'category': category, 'label': label, 'time': t,
                         'c2w': body_camera(actor, t, duration, offset), 'fov': 65,
                         'width': width, 'height': height, 'hide_ego': False, **extra})
    for index, t in enumerate(times):
        tag = f't{index:02}'
        add(f'chase-{tag}', 'chase', f'Chase · {t:g}s', t, [-7.5, -.25, 3.2])
        add(f'street-{tag}', 'street-level', f'Street level · {t:g}s', t, [-7.5, -.25, 1.75])
        for side in [-1, 1]:
            add(f'lateral-{tag}-{side:+d}', 'lateral', f'Lateral {side * .75:+g}m · {t:g}s', t, [-7.5, -.25 + side * .75, 3.2])
        for angle in range(0, 360, 60):
            a = math.radians(angle)
            add(f'orbit-{tag}-{angle:03}', f'orbit-{tag}', f'Orbit {angle}° · frozen {t:g}s', t,
                [7.5 * math.cos(a), 7.5 * math.sin(a), 4.2])
        for angle in [0, 120, 240]:
            a = math.radians(angle)
            add(f'high-{tag}-{angle:03}', f'high-orbit-{tag}', f'High orbit {angle}° · frozen {t:g}s', t,
                [10 * math.cos(a), 10 * math.sin(a), 8.0])
        for role in CAMERAS:
            pose, basis = calibrated_camera(data['cameras'][role], t)
            # Preserve the calibrated image aspect and intrinsics, rather than
            # stretching its rays into the 16:9 chase movie format.
            source_height = max(64, round(width * data['height'] / data['width'] / 2) * 2)
            contacts.append({'id': f'camera-{tag}-{role}', 'category': f'rig-cameras-{tag}',
                             'label': f'{role.replace("_", " ")} · {t:g}s', 'time': t, 'c2w': pose,
                             'K': data['cameras'][role]['K'], 'intrinsic_size': [data['width'], data['height']],
                             'width': width, 'height': source_height, 'hide_ego': True,
                             'camera_role': role, 'pose_basis': basis})
    count = round(duration * fps)
    if count < 1 or abs(count - duration * fps) > 1e-6:
        raise ValueError('Duration must contain an integer number of frame intervals')
    if movie_camera not in ('chase', 'paused-orbit', 'moving-orbit'):
        raise ValueError('Unknown movie camera')
    def movie_pose(i):
        t = duration / 2 if movie_camera == 'paused-orbit' else duration * i / count
        angle = math.pi + 2 * math.pi * i / count
        offset = [-7.5, -.25, 3.2] if movie_camera == 'chase' else [7.5 * math.cos(angle), 7.5 * math.sin(angle), 3.2]
        return t, body_camera(actor, t, duration, offset)
    movie = [{'id': f'{movie_camera}-{i:05}', 'time': movie_pose(i)[0],
              'c2w': movie_pose(i)[1],
              'fov': 65, 'width': width, 'height': height, 'hide_ego': False}
             for i in range(count + 1)]
    return {'schema_version': 1, 'duration': duration, 'fps': fps, 'contacts': contacts, 'movie': movie, 'movie_camera':movie_camera,
            'camera_axes': 'Rig metres; camera-to-world columns right, down, forward (OpenCV)',
            'rig_camera_note': 'Rendered calibrated trajectory views; no claim of original RGB photographs.',
            'endpoint_policy': 'Inclusive final frame; actor support uses the replay 3ms boundary tolerance.'}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Capture template changed; review the isolated adapter before rendering: ' + old[:70])
    return text.replace(old, new, 1)


def capture_sources(project):
    """Adapt verified local capture templates into private output copies only."""
    source = Path(__file__).resolve().parents[2] / 'processing'
    js = (source / 'capture.js').read_text()
    js = replace_once(js, 'data=await response.json();', 'data=await response.json();data.egoActor??=data.followActor;')
    js = replace_once(js, "data.worlds.find(w=>w.id===data.defaultWorld)", "data.worlds.find(w=>w.id===(new URLSearchParams(location.search).get('world')??data.defaultWorld))")
    js = replace_once(js, 'frame=async(time,width,height)=>', 'frame=async(time,width,height,sample)=>')
    start = js.index('    // Follow heading on a turning drive')
    end = js.index('    scene.updateMatrixWorld(true);', start)
    js = js[:start] + '''    if(!sample?.c2w)throw new Error('Missing explicit matched camera');
    const matrix=new THREE.Matrix4().set(...sample.c2w.flat());
    matrix.multiply(new THREE.Matrix4().makeScale(1,-1,-1));
    matrix.decompose(camera.position,camera.quaternion,camera.scale);
    if(sample.K){
      const [w,h]=sample.intrinsic_size,K=sample.K,n=camera.near,f=camera.far;
      camera.projectionMatrix.set(2*K[0][0]/w,0,1-2*K[0][2]/w,0,
        0,2*K[1][1]/h,2*K[1][2]/h-1,0,0,0,-(f+n)/(f-n),-2*f*n/(f-n),0,0,-1,0);
      camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
    }else{camera.fov=sample.fov??65;camera.aspect=width/height;camera.updateProjectionMatrix();}
    if(sample.hide_ego)for(const item of actors)if(item.track.id===data.egoActor)item.object.visible=false;
    if(sample.hide_actors)for(const item of actors)item.object.visible=false;
''' + js[end:]
    js = replace_once(js, 'return {time,ego:ego.position,yaw:ego.yaw,camera:camera.position.toArray(),frame:frameCount,visibleActors};',
        '''return {sample_id:sample.id,time,ego:ego.position,yaw:ego.yaw,camera:camera.position.toArray(),
      camera_c2w_opencv:Array.from({length:4},(_,r)=>Array.from({length:4},(_,c)=>
        camera.matrixWorld.elements[c*4+r]*(c===1||c===2?-1:1))),projection_matrix:camera.projectionMatrix.toArray(),
      frame:frameCount,world:selected.id,visibleActors:actors.filter(a=>a.object.visible).map(a=>({
        id:a.track.id,asset:a.track.file,position:a.object.position.toArray(),yaw:a.object.rotation.z,
        matrix_world:a.object.matrixWorld.toArray()}))};''')
    driver = (source / 'capture.mjs').read_text()
    driver = replace_once(driver, "  encoder=spawn('ffmpeg'", "  let encoderDone,encoderError='';\n  if(cfg.video){\n  encoder=spawn('ffmpeg'")
    driver = replace_once(driver, "  let encoderError='';encoder.stderr", "  encoder.stderr")
    driver = replace_once(driver, "  const encoderDone=once(encoder,'close');", "  encoderDone=once(encoder,'close');\n  }")
    driver = replace_once(driver, 'const count=Math.round(cfg.duration*cfg.fps),frames=[];', 'const count=cfg.samples.length-1,frames=[];let lastWidth=cfg.width,lastHeight=cfg.height;')
    driver = replace_once(driver, 'const time=cfg.duration*index/count;', '''const sample=cfg.samples[index],time=sample.time;
    const width=sample.width??cfg.width,height=sample.height??cfg.height;
    if(width!==lastWidth||height!==lastHeight){await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});lastWidth=width;lastHeight=height;}''')
    driver = replace_once(driver, '${cfg.width},${cfg.height})', '${width},${height},${JSON.stringify(sample)})')
    driver = replace_once(driver, "const bytes=Buffer.from(screenshot.data,'base64');", "const bytes=Buffer.from(screenshot.data,'base64');\n    if(!cfg.video)fs.writeFileSync(path.join(path.dirname(cfg.output),sample.id+'.png'),bytes);")
    driver = replace_once(driver, "if(!encoder.stdin.write(bytes))", "if(encoder&&!encoder.stdin.write(bytes))")
    driver = replace_once(driver, '  encoder.stdin.end();', '  if(cfg.video){\n  encoder.stdin.end();')
    driver = replace_once(driver, '  fs.renameSync(outputPartial,cfg.output);', '  fs.renameSync(outputPartial,cfg.output);\n  }')
    driver = replace_once(driver, "video_sha256:crypto.createHash('sha256').update(fs.readFileSync(cfg.output)).digest('hex'),", "video_sha256:cfg.video?crypto.createHash('sha256').update(fs.readFileSync(cfg.output)).digest('hex'):null,")
    driver = replace_once(driver, "camera:'Ego-yaw-relative eye[-7.5,-0.25,3.2], target body center+[0,0,0.72], vertical FOV65',", "camera:'Explicit shared camera program; each frame records its OpenCV pose and projection matrix',program_sha256:cfg.program_sha256,")
    return (source / 'capture.html').read_text(), js, driver, {p.name: digest(p) for p in [source / 'capture.js', source / 'capture.mjs', source / 'capture.html']}


def verify_frames(report, samples):
    """Check real renderer output against the prescribed cameras and times."""
    frames = report['frames']
    if report['frame_count'] != len(samples) or len(frames) != len(samples):
        raise ValueError('The renderer omitted or added an inspection frame')
    for frame, sample in zip(frames, samples):
        if frame['sample_id'] != sample['id'] or frame['time'] != sample['time']:
            raise ValueError('The renderer changed a prescribed sample or time')
        if not np.allclose(frame['camera_c2w_opencv'], sample['c2w'], rtol=0, atol=1e-8):
            raise ValueError('Rendered camera differs from the shared camera program')
    return [{k: frame[k] for k in ('sample_id', 'time', 'camera_c2w_opencv', 'projection_matrix', 'visibleActors')} for frame in frames]


def run_owned(command, timeout):
    process = subprocess.Popen(command, start_new_session=True)
    try:
        code = process.wait(timeout=timeout)
        if code:
            raise subprocess.CalledProcessError(code, command)
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        raise


def contact_sheets(output, worlds, samples):
    from PIL import Image, ImageDraw, ImageFont
    font_path = Path('/System/Library/Fonts/Supplemental/Arial.ttf')
    font = ImageFont.truetype(str(font_path), 15) if font_path.exists() else ImageFont.load_default()
    categories = list(dict.fromkeys(s['category'] for s in samples))
    sheets = []
    destination = output / 'contacts'
    destination.mkdir()
    for category in categories:
        rows = [s for s in samples if s['category'] == category]
        for page in range(0, len(worlds), 3):
            group = worlds[page:page + 3]
            canvas = Image.new('RGB', (384 * len(group), 42 + 242 * len(rows)), '#101820')
            draw = ImageDraw.Draw(canvas)
            for column, world in enumerate(group):
                draw.text((column * 384 + 8, 10), world['name'][:44], fill='white', font=font)
                for row, sample in enumerate(rows):
                    with Image.open(output / world['id'] / 'contact' / (sample['id'] + '.png')) as image:
                        image.thumbnail((384, 216))
                        canvas.paste(image, (column * 384 + (384 - image.width) // 2, 42 + row * 242))
                    draw.text((column * 384 + 8, 42 + row * 242 + 218), sample['label'], fill='white', font=font)
            path = destination / f'{category}-page{page // 3 + 1}.jpg'
            canvas.save(path, quality=93)
            sheets.append({'category': category, 'file': str(path.relative_to(output)),
                           'world_ids': [w['id'] for w in group], 'sample_ids': [s['id'] for s in rows], 'sha256': digest(path)})
    return sheets


def default_chrome():
    configured = os.environ.get('RIG_CHROME')
    if configured:
        return configured
    candidates = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell'))
    return str(candidates[-1]) if candidates else shutil.which('chromium') or shutil.which('google-chrome')


def inspect(manifest, output, *, project=ROOT, vendor=None, chrome=None, node=None,
            mode='contact', times=None, world_ids=None, width=1280, height=720, fps=24, timeout=1800,
            contact_program=None, movie_camera='chase'):
    manifest, output, project = Path(manifest).resolve(), Path(output).resolve(), Path(project).resolve()
    if output.exists():
        raise FileExistsError('Use a new inspection output directory: ' + str(output))
    data, files = prepare(manifest)
    if world_ids:
        by_id = {w['id']: w for w in data['worlds']}
        if len(world_ids) != len(set(world_ids)) or set(world_ids) - set(by_id):
            raise ValueError('Requested world ids must be known and unique')
        data['worlds'] = [by_id[identifier] for identifier in world_ids]
    if mode not in ('contact', 'full'):
        raise ValueError('Mode must be contact or full')
    times = times if times is not None else [data['duration'] * ratio for ratio in (1/6, 1/2, 5/6)]
    program = camera_program(data, times, width, height, fps, movie_camera)
    if contact_program is not None:
        if mode != 'contact' or not contact_program:
            raise ValueError('Explicit camera samples require nonempty contact mode')
        identifiers = [sample['id'] for sample in contact_program]
        if len(set(identifiers)) != len(identifiers) or any(not re.fullmatch(r'[A-Za-z0-9_-]+', identifier) for identifier in identifiers):
            raise ValueError('Camera sample ids must be unique safe filenames')
        for sample in contact_program:
            if not 0 <= sample['time'] <= data['duration']:
                raise ValueError('Camera sample time is outside the replay')
            pose = np.asarray(sample['c2w'], float)
            if pose.shape != (4, 4) or not np.isfinite(pose).all():
                raise ValueError('Camera sample needs a finite 4x4 pose')
        program['contacts'] = contact_program
        program['movie'] = []
        program['rig_camera_note'] = 'Explicit calibrated camera samples; provenance is recorded by the caller.'
    html, js, driver, source_hashes = capture_sources(project)
    chrome, node = chrome or default_chrome(), node or shutil.which('node')
    if not chrome or not Path(chrome).is_file() or not node or not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise FileNotFoundError('Configure Chromium, node, ffmpeg and ffprobe before inspection')
    vendor = Path(vendor) if vendor else project / 'data/assets/pipeline/vendor'
    output.mkdir(parents=True)
    started = time.monotonic()
    receipt = {'schema_version': 1, 'status': 'running', 'mode': mode, 'source_manifest_sha256': digest(manifest),
               'source_capture_sha256': source_hashes, 'shared_actor_tracks_sha256': hashlib.sha256(json.dumps(data['actors'], sort_keys=True).encode()).hexdigest(),
               'inputs': [{'file': str(source), 'published_file': target, 'sha256': digest(source)} for source, target in files],
               'notes': ['No model/API generation; rendering existing persistent fields.',
                         'All worlds share one actor bank, camera program, lighting and renderer.',
                         'Rig camera sheets are rendered calibrated views, not original photos.']}
    save(output / 'inspection.json', receipt)
    # Resolve source-relative asset/credit paths before writing a private copy.
    raw = json.loads(manifest.read_text())
    by_id = {w['id']: w for w in raw['worlds']}
    raw['worlds'] = [by_id[world['id']] for world in data['worlds']]
    raw['defaultWorld'] = raw['worlds'][0]['id']
    for item in [*raw['worlds'], *raw['actors']]:
        item['file'] = str((manifest.parent / item['file']).resolve())
    if raw.get('creditsFile'):
        raw['creditsFile'] = str((manifest.parent / raw['creditsFile']).resolve())
    save(output / 'manifest.json', raw)
    save(output / 'camera-program.json', program)
    presentation = output / 'presentation'
    server = None
    try:
        publish(output / 'manifest.json', presentation, project, vendor)
        (presentation / 'capture.html').write_text(html)
        (presentation / 'capture.js').write_text(js)
        (output / 'capture.mjs').write_text(driver)
        receipt['capture_adapter_sha256'] = {p.name: digest(p) for p in [presentation / 'capture.js', output / 'capture.mjs']}
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *_args):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=str(presentation)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        reports = []
        baseline_frames = {}
        for world in data['worlds']:
            for phase in (['contact', 'movie'] if mode == 'full' else ['contact']):
                destination = output / world['id'] / phase
                destination.mkdir(parents=True)
                config = {'url': f'http://127.0.0.1:{server.server_port}/capture.html?world={world["id"]}',
                          'chrome': str(chrome), 'output': str(destination / (movie_camera + '.mp4')), 'poster': str(destination / 'poster.jpg'),
                          'receipt': str(destination / 'render.json'), 'profile': str(destination / 'chrome-profile'),
                          'width': width, 'height': height, 'fps': fps, 'duration': data['duration'],
                          'samples': program['contacts' if phase == 'contact' else 'movie'],
                          'video': phase == 'movie', 'program_sha256': digest(output / 'camera-program.json')}
                save(destination / 'request.json', config)
                run_owned([str(node), str(output / 'capture.mjs'), str(destination / 'request.json')], timeout)
                report = json.loads((destination / 'render.json').read_text())
                actual = verify_frames(report, config['samples'])
                if phase not in baseline_frames:
                    baseline_frames[phase] = actual
                elif actual != baseline_frames[phase]:
                    raise ValueError('World variants did not use identical cameras and visible actors')
                if phase == 'movie':
                    probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,nb_frames:format=duration', '-of', 'json', config['output']]))
                    expected = len(program['movie'])
                    stream = probe['streams'][0]
                    if (int(stream['nb_frames']) != expected or stream['width'] != width or stream['height'] != height
                            or abs(float(probe['format']['duration']) - expected / fps) > .002):
                        raise ValueError('Encoded chase movie has an unexpected frame count or duration')
                    report['video_probe'] = probe
                    save(destination / 'render.json', report)
                reports.append({'world_id': world['id'], 'phase': phase, 'receipt': str((destination / 'render.json').relative_to(output)),
                                'seconds': report['seconds'], 'renderer': report['renderer'], 'frame_count': report['frame_count'],
                                'video_sha256': report['video_sha256']})
        receipt.update(status='complete', seconds=time.monotonic() - started, renders=reports,
                       contacts=contact_sheets(output, data['worlds'], program['contacts']),
                       matched_cameras_and_visible_actors=True, camera_program_sha256=digest(output / 'camera-program.json'))
        if any(digest(row['file']) != row['sha256'] for row in receipt['inputs']):
            raise ValueError('An inspection input changed during rendering')
        save(output / 'inspection.json', receipt)
    except BaseException as exc:
        receipt.update(status='failed', seconds=time.monotonic() - started, error=str(exc))
        save(output / 'inspection.json', receipt)
        raise
    finally:
        if server:
            server.shutdown()
            server.server_close()
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--mode', choices=['contact', 'full'], default='contact')
    parser.add_argument('--movie-camera', choices=['chase', 'paused-orbit', 'moving-orbit'], default='chase')
    parser.add_argument('--times', nargs='+', type=float)
    parser.add_argument('--worlds', nargs='+')
    parser.add_argument('--project', type=Path, default=ROOT)
    parser.add_argument('--vendor', type=Path)
    parser.add_argument('--chrome')
    parser.add_argument('--node')
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--fps', type=int, default=24)
    parser.add_argument('--timeout', type=float, default=1800)
    args = vars(parser.parse_args())
    args['world_ids'] = args.pop('worlds')
    result = inspect(**args)
    print(json.dumps({'status': result['status'], 'seconds': result['seconds']}))


if __name__ == '__main__':
    main()
