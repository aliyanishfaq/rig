"""Publish persistent street variants with one shared set of rigid moving assets.

All poses use Rig's metric X-forward/Y-left/Z-up world. Actor geometry is local
nose +X, up +Z; optional assetToLocal and then assetYaw correct its fixed basis.
Camera c2w matrices use OpenCV camera axes. This publisher does not estimate or
extend tracks, change their timestamps, or bake moving vehicles into a field.
"""

import argparse
import hashlib
import html
import json
import math
import re
from rig_pipeline.reconstruction.sequence import ROOT
import shutil
import struct
from pathlib import Path
from tempfile import TemporaryDirectory


CAMERAS = ('front', 'back', 'left_pillar', 'right_pillar', 'left_repeater', 'right_repeater')


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{label} must be finite')
    return value


def _positive(value, label):
    if _number(value, label) <= 0:
        raise ValueError(f'{label} must be positive')
    return value


def _vector(value, size, label):
    if not isinstance(value, list) or len(value) != size:
        raise ValueError(f'{label} must have {size} values')
    return [_number(v, label) for v in value]


def _matrix(value, label, rigid=False):
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError(f'{label} must be a row-major 4 by 4 matrix')
    result = [_vector(row, 4, label) for row in value]
    if any(abs(a-b) > 1e-6 for a, b in zip(result[3], [0, 0, 0, 1])):
        raise ValueError(f'{label} must be affine')
    r = result
    det = (r[0][0]*(r[1][1]*r[2][2]-r[1][2]*r[2][1])
           - r[0][1]*(r[1][0]*r[2][2]-r[1][2]*r[2][0])
           + r[0][2]*(r[1][0]*r[2][1]-r[1][1]*r[2][0]))
    if abs(det) < 1e-9:
        raise ValueError(f'{label} is singular')
    if rigid:
        errors = [abs(sum(r[k][i]*r[k][j] for k in range(3)) - int(i == j))
                  for i in range(3) for j in range(3)]
        if max(errors) > 1e-3 or abs(det-1) > 1e-3:
            raise ValueError(f'{label} must be a rigid camera pose with a proper rotation')
    return result


def _intrinsic(value, label):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f'{label} must be 3 by 3')
    result = [_vector(row, 3, label) for row in value]
    _positive(result[0][0], label)
    _positive(result[1][1], label)
    if any(abs(v) > 1e-7 for v in [result[0][1], result[1][0], result[2][0], result[2][1], result[2][2]-1]):
        raise ValueError(f'{label} must be a rectified pinhole intrinsic matrix without skew')
    return result


def _identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ValueError(f'{label} must contain only letters, numbers, hyphens or underscores')
    return value


def _timeline(samples, duration, label):
    if not isinstance(samples, list) or not samples:
        raise ValueError(f'{label} requires timed samples')
    previous = -math.inf
    for sample in samples:
        t = _number(sample.get('t'), f'{label}.t')
        if t <= previous:
            raise ValueError(f'{label} times must be strictly increasing')
        previous = t
    if samples[0]['t'] > duration or samples[-1]['t'] < 0:
        raise ValueError(f'{label} must overlap the replay')


def _check_glb(source):
    """Reject external resources and decoder extensions absent from this viewer."""
    with source.open('rb') as stream:
        header = stream.read(20)
        if len(header) != 20:
            raise ValueError(f'Incomplete GLB: {source}')
        magic, version, total, length, kind = struct.unpack('<5I', header)
        if magic != 0x46546c67 or version != 2 or total != source.stat().st_size or kind != 0x4e4f534a:
            raise ValueError(f'Invalid GLB: {source}')
        if length > total-20:
            raise ValueError(f'Invalid GLB JSON length: {source}')
        data = json.loads(stream.read(length))
    for item in [*data.get('buffers', []), *data.get('images', [])]:
        uri = item.get('uri', '')
        if uri and not uri.startswith('data:'):
            raise ValueError(f'GLB must embed its resources: {source}')
    unsupported = {'KHR_draco_mesh_compression', 'EXT_meshopt_compression', 'KHR_texture_basisu'}
    if unsupported.intersection(data.get('extensionsRequired', [])):
        raise ValueError(f'GLB requires a decoder not included in this viewer: {source}')
    if data.get('animations'):
        raise ValueError(f'Actors must be frozen geometry; remove embedded GLB animations: {source}')


def _asset(item, manifest, label):
    source = (manifest.parent / item['file']).resolve()
    if not source.is_file() or source.stat().st_size == 0:
        raise FileNotFoundError(source)
    kind = item.get('kind', 'glb' if source.suffix.lower() == '.glb' else 'splat')
    if kind == 'glb':
        if source.suffix.lower() != '.glb':
            raise ValueError(f'{label} must use a self-contained .glb file')
        _check_glb(source)
    elif kind == 'splat':
        if source.suffix.lower() not in {'.ply', '.spz', '.splat', '.ksplat'}:
            raise ValueError(f'{label} requires a supported Gaussian asset')
        if source.suffix.lower() == '.ply':
            with source.open('rb') as stream:
                header = stream.read(16384).split(b'end_header', 1)[0]
            if not header.startswith(b'ply\n') or b'property float f_dc_0' not in header or b'property float opacity' not in header:
                raise ValueError(f'{label} must be a Gaussian PLY, not an unconnected point cloud')
    else:
        raise ValueError(f'{label} has unsupported asset kind {kind!r}')
    return source, kind


def prepare(manifest):
    """Validate a complete comparison before writing any presentation files."""
    raw = json.loads(manifest.read_text())
    duration = _positive(raw['duration'], 'duration')
    start = _number(raw.get('start', 0), 'start')
    if not 0 <= start <= duration:
        raise ValueError('start must fall within the replay')
    width, height = raw['width'], raw['height']
    for label, value in [('width', width), ('height', height)]:
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f'{label} must be a positive integer')
    if set(raw.get('cameras', {})) != set(CAMERAS):
        raise ValueError('Exactly the six named Rig cameras are required')
    data = {'title': str(raw.get('title', 'Moving worlds')), 'duration': duration,
            'start': start, 'width': width, 'height': height, 'cameras': {},
            'worlds': [], 'actors': [], 'views': []}
    if raw.get('background'):
        data['background'] = str(raw['background'])
    if raw.get('lighting') is not None:
        lighting = raw['lighting']
        data['lighting'] = {}
        for name in ('skyColor', 'groundColor', 'sunColor'):
            if name in lighting:
                if not isinstance(lighting[name], str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', lighting[name]):
                    raise ValueError(f'lighting.{name} must be a six-digit hex color')
                data['lighting'][name] = lighting[name]
        for name in ('ambientIntensity', 'sunIntensity'):
            if name in lighting:
                value = _number(lighting[name], f'lighting.{name}')
                if value < 0:
                    raise ValueError('Lighting intensity cannot be negative')
                data['lighting'][name] = value
        if 'sunPosition' in lighting:
            position = _vector(lighting['sunPosition'], 3, 'lighting.sunPosition')
            if sum(v*v for v in position) < 1e-10:
                raise ValueError('Directional light position cannot be the origin')
            data['lighting']['sunPosition'] = position
    for name in CAMERAS:
        camera = raw['cameras'][name]
        _timeline(camera['frames'], duration, f'camera {name}')
        frames = [{'t': frame['t'], 'c2w': _matrix(frame['c2w'], f'{name}.c2w', rigid=True)} for frame in camera['frames']]
        # Actual exposures differ by camera. Preserve their times, including
        # support frames just outside the visible clip, rather than retiming
        # photographs. At an uncovered boundary the viewer holds that camera's
        # nearest real pose; reject substantially incomplete trajectories.
        if frames[0]['t'] > .5 or frames[-1]['t'] < duration-.5:
            raise ValueError(f'Camera {name} does not cover the replay boundaries')
        data['cameras'][name] = {'K': _intrinsic(camera['K'], f'{name}.K'), 'frames': frames}
        if camera.get('name'):
            data['cameras'][name]['name'] = str(camera['name'])
    files, ids = [], set()
    for item in raw.get('worlds', []):
        world_id = _identifier(item['id'], 'world id')
        if world_id in ids:
            raise ValueError(f'Duplicate world: {world_id}')
        ids.add(world_id)
        source, kind = _asset(item, manifest, f'world {world_id}')
        target = f'worlds/{world_id}{source.suffix.lower()}'
        world = {'id': world_id, 'name': str(item['name']), 'file': target, 'kind': kind}
        if item.get('worldFromAsset') is not None:
            world['worldFromAsset'] = _matrix(item['worldFromAsset'], f'{world_id}.worldFromAsset')
        if item.get('actors') or item.get('cameras'):
            raise ValueError('All worlds must share the top-level actor tracks and cameras')
        data['worlds'].append(world)
        files.append((source, target))
    if not ids:
        raise ValueError('At least one persistent world is required')
    data['defaultWorld'] = raw.get('defaultWorld', data['worlds'][0]['id'])
    if data['defaultWorld'] not in ids:
        raise ValueError('defaultWorld must identify an available world')
    ids = set()
    for item in raw.get('actors', []):
        actor_id = _identifier(item['id'], 'actor id')
        if actor_id in ids:
            raise ValueError(f'Duplicate actor: {actor_id}')
        ids.add(actor_id)
        _timeline(item['samples'], duration, f'actor {actor_id}')
        source, kind = _asset(item, manifest, f'actor {actor_id}')
        target = f'actors/{actor_id}{source.suffix.lower()}'
        actor = {'id': actor_id, 'kind': kind, 'file': target,
                 'maxGap': _positive(item.get('maxGap', .8), f'{actor_id}.maxGap'),
                 'samples': [{'t': sample['t'], 'position': _vector(sample['position'], 3, f'{actor_id}.position'),
                              'yaw': _number(sample['yaw'], f'{actor_id}.yaw')} for sample in item['samples']]}
        if item.get('dimensions_m') is not None:
            actor['dimensions_m'] = _vector(item['dimensions_m'], 3, f'{actor_id}.dimensions_m')
            for dimension in actor['dimensions_m']:
                _positive(dimension, f'{actor_id}.dimensions_m')
        if item.get('assetToLocal') is not None:
            actor['assetToLocal'] = _matrix(item['assetToLocal'], f'{actor_id}.assetToLocal')
        if item.get('assetYaw') is not None:
            actor['assetYaw'] = _number(item['assetYaw'], f'{actor_id}.assetYaw')
        data['actors'].append(actor)
        files.append((source, target))
    if not ids:
        raise ValueError('A moving replay requires actual actor assets and tracks')
    if raw.get('followActor') is not None:
        if _identifier(raw['followActor'], 'followActor') not in ids:
            raise ValueError('followActor must identify one of the shared actor tracks')
        data['followActor'] = raw['followActor']
        label = raw.get('followLabel', 'Follow SUV')
        if not isinstance(label, str) or not label.strip():
            raise ValueError('followLabel must be a nonempty string')
        data['followLabel'] = label
    if raw.get('egoActor') is not None:
        if _identifier(raw['egoActor'], 'egoActor') not in ids:
            raise ValueError('egoActor must identify one of the shared actor tracks')
        data['egoActor'] = raw['egoActor']
    initial_view = raw.get('initialView', 'orbit')
    if (not isinstance(initial_view, str) or initial_view not in {'orbit', 'follow'}
            or (initial_view == 'follow' and not data.get('followActor'))):
        raise ValueError('initialView must be orbit, or follow with an available followActor')
    if not isinstance(raw.get('autoplay', False), bool):
        raise ValueError('autoplay must be a boolean')
    if not isinstance(raw.get('loop', False), bool):
        raise ValueError('loop must be a boolean')
    data.update(initialView=initial_view, autoplay=raw.get('autoplay', False), loop=raw.get('loop', False))
    for view in raw.get('views', []):
        fov = _positive(view.get('fov', 65), 'view.fov')
        if fov >= 170:
            raise ValueError('view.fov must be below 170 degrees')
        entry = {'name': str(view['name']), 'c2w': _matrix(view['c2w'], 'view.c2w', rigid=True),
                 'fov': fov, 'focusDistance': _positive(view.get('focusDistance', 12), 'view.focusDistance')}
        if view.get('anchorActor') is not None:
            if _identifier(view['anchorActor'], 'view.anchorActor') not in ids:
                raise ValueError('view.anchorActor must identify a shared actor')
            entry['anchorActor'] = view['anchorActor']
        data['views'].append(entry)
    if not data['views']:
        raise ValueError('An initial orbit view is required')
    if raw.get('creditsFile') is not None:
        if not isinstance(raw['creditsFile'], str) or not raw['creditsFile'].strip():
            raise ValueError('creditsFile must name a local text file')
        credits = (manifest.parent / raw['creditsFile']).resolve()
        if not credits.is_file():
            raise FileNotFoundError(credits)
        if not credits.read_text(encoding='utf-8').strip():
            raise ValueError('creditsFile must contain attribution text')
        data['credits'] = 'credits.html'
        files.append((credits, 'credits.html'))
    return data, files


def publish(manifest, output, project, vendor=None):
    manifest, output, project = Path(manifest), Path(output), Path(project)
    if output.exists():
        raise FileExistsError(output)
    data, files = prepare(manifest)
    vendor = Path(vendor) if vendor else project / 'data/reconstruction/world-loop-001/presentation/vendor'
    if not vendor.is_dir():
        raise FileNotFoundError(f'Offline Three/Spark vendor directory: {vendor}')
    addons = project / 'rig-pipeline/node_modules/three/examples/jsm'
    required = ['loaders/GLTFLoader.js', 'utils/BufferGeometryUtils.js']
    for name in required:
        if not (addons / name).is_file():
            raise FileNotFoundError(addons / name)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.moving-worlds-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'presentation'
        shutil.copytree(Path(__file__).resolve().parents[2] / 'replay/moving-worlds', staged)
        app_version = hashlib.sha256((staged / 'app.js').read_bytes()).hexdigest()[:12]
        index = staged / 'index.html'
        index.write_text(index.read_text().replace('src="./app.js"', f'src="./app.js?v={app_version}"'))
        shutil.copy2(Path(__file__).resolve().parents[2] / 'replay/replay-sampling.js', staged / 'replay-sampling.js')
        shutil.copytree(vendor, staged / 'vendor')
        for name in required:
            destination = staged / 'vendor/addons' / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(addons / name, destination)
        for source, name in files:
            destination = staged / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if name == 'credits.html':
                attribution = html.escape(source.read_text(encoding='utf-8'))
                destination.write_text('<!doctype html><html lang="en"><meta charset="utf-8">'
                                       '<meta name="viewport" content="width=device-width,initial-scale=1">'
                                       '<title>Rig · Credits</title><style>body{max-width:65rem;margin:3rem auto;'
                                       'padding:0 1.5rem;background:#101820;color:#edf3f5;font:16px system-ui}'
                                       'pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:1.6}'
                                       '</style><h1>Credits</h1><pre>' + attribution + '</pre></html>', encoding='utf-8')
            else:
                destination.symlink_to(source)
        (staged / 'worlds.json').write_text(json.dumps(data, indent=2, allow_nan=False) + '\n')
        if output.exists():
            raise FileExistsError(output)
        staged.rename(output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--project', type=Path, default=ROOT)
    parser.add_argument('--vendor', type=Path, help='Existing offline Three/Spark vendor directory')
    args = parser.parse_args()
    print(publish(args.manifest, args.output, args.project, args.vendor))
