"""Compare persistent fields at actual conditioning cameras, never holdouts.

These diagnostics can detect a source-view regression. They do not establish
quality under orbit or authorize promoting a candidate without those checks.
One shared RGB gain across every camera separates exposure from disagreement.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time

import numpy as np
from PIL import Image, ImageFilter

from .inspect_variants import inspect, save, digest


def metrics(pairs):
    if not pairs or any(not mask.any() for _, _, mask in pairs):
        raise ValueError('Every scored camera needs static evidence')
    numerator = sum((prediction[mask] * target[mask]).sum(axis=0) for target, prediction, mask in pairs)
    denominator = sum((prediction[mask] ** 2).sum(axis=0) for _, prediction, mask in pairs)
    gain = np.clip(numerator / np.maximum(denominator, 1e-9), .5, 2.)
    rows = []
    for target, prediction, mask in pairs:
        corrected = np.clip(prediction * gain, 0., 1.)
        edges = []
        for axis in (0, 1):
            support = np.take(mask, range(mask.shape[axis]-1), axis=axis) & np.take(mask, range(1, mask.shape[axis]), axis=axis)
            if support.any():
                edges.append(np.abs(np.diff(target, axis=axis) - np.diff(corrected, axis=axis))[support].mean())
        rows.append({'pixels':int(mask.sum()), 'mae':float(np.abs(target-prediction)[mask].mean()),
                     'shared_gain_mae':float(np.abs(target-corrected)[mask].mean()),
                     'shared_gain_gradient_mae':float(np.mean(edges)) if edges else None})
    return {'shared_rgb_gain':gain.tolist(), 'views':rows,
            **{key:float(np.mean([r[key] for r in rows if r[key] is not None]))
               for key in ('mae', 'shared_gain_mae', 'shared_gain_gradient_mae')}}


def evaluate(prepared, manifest, output, world_ids=None, anchor=None):
    prepared, manifest, output = Path(prepared), Path(manifest), Path(output)
    if output.exists():
        raise FileExistsError(output)
    data = json.loads(prepared.read_text())
    duration = float(data['duration_seconds'])
    selected = [v for v in data['views'] if anchor is None or v['id'].startswith(anchor+'-')]
    if not selected or any(v.get('split') != 'train' for v in selected):
        raise ValueError('Use only the explicitly retained conditioning/train views')
    program, sources = [], []
    for view in selected:
        image_path, mask_path = Path(view['image_path']), Path(view['keep_mask_path'])
        if digest(image_path) != view['image_sha256'] or digest(mask_path) != view['keep_mask_sha256']:
            raise ValueError('Conditioning image or keep mask changed')
        width, height = view['width'], view['height']
        target = np.asarray(Image.open(image_path).convert('RGB'), np.float64)/255.
        mask = np.asarray(Image.open(mask_path).convert('L').filter(ImageFilter.MinFilter(11))) > 250
        if target.shape != (height, width, 3) or mask.shape != (height, width):
            raise ValueError('Conditioning intrinsics and image dimensions disagree')
        if mask.mean() < .005:
            continue
        sample = {'id':view['id'], 'category':'conditioning-cameras', 'label':view['id']+' · actual source pose',
                  'time':float(np.clip(view['time_seconds'],0,duration)), 'source_exposure_seconds':view['time_seconds'],
                  'c2w':view['c2w'], 'K':view['K'], 'intrinsic_size':[width,height],
                  'width':width, 'height':height, 'hide_ego':True, 'hide_actors':True}
        program.append(sample)
        sources.append((view,target,mask))
    if not sources:
        raise ValueError('No retained static camera evidence remains')
    output.mkdir(parents=True)
    started = time.monotonic()
    inspection = inspect(manifest, output/'renders', mode='contact', world_ids=world_ids,
                         width=640, height=416, contact_program=program)
    worlds = list(dict.fromkeys(row['world_id'] for row in inspection['renders']))
    scores = {}
    for world in worlds:
        pairs=[]
        for view,target,mask in sources:
            prediction = np.asarray(Image.open(output/'renders'/world/'contact'/(view['id']+'.png')).convert('RGB'),np.float64)/255.
            pairs.append((target,prediction,mask))
        score=metrics(pairs)
        for row,(view,_,_) in zip(score['views'],sources):
            row['id']=view['id'];row['camera']=view['camera']
        scores[world]=score
    receipt={'schema_version':1, 'scope':'Conditioning cameras only; not heldout scores or orbit quality',
             'prepared_sha256':digest(prepared), 'manifest_sha256':digest(manifest),
             'mask_policy':'Original static keep mask eroded5 pixels; all actors hidden',
             'gain_policy':'One shared per-channel RGB gain fitted across every selected camera, clamped0.5–2.0',
             'aggregation':'Equal mean across retained camera exposures', 'seconds':time.monotonic()-started,
             'sources':[{'id':v['id'],'split':v['split'],'image_sha256':v['image_sha256'],'keep_mask_sha256':v['keep_mask_sha256'],
                         'K':v['K'],'c2w':v['c2w'],'source_exposure_seconds':v['time_seconds']} for v,_,_ in sources],
             'worlds':scores}
    save(output/'scores.json',receipt)
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prepared',type=Path);parser.add_argument('manifest',type=Path);parser.add_argument('output',type=Path)
    parser.add_argument('--worlds',nargs='+');parser.add_argument('--anchor',help='Conditioning frame id prefix, e.g.001')
    args=parser.parse_args()
    result=evaluate(args.prepared,args.manifest,args.output,args.worlds,args.anchor)
    print(json.dumps({'seconds':result['seconds'],'worlds':{key:{k:v[k] for k in ['mae','shared_gain_mae','shared_gain_gradient_mae']} for key,v in result['worlds'].items()}}))
