"""Apply one source-derived RGB gain to a persistent SH0 field, without refitting geometry."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import numpy as np
from rig_pipeline.providers.blend import read_ply
from rig_pipeline.providers.client import digest, save


def correct(source, score_path, world_id, output):
    source, score_path, output = Path(source), Path(score_path), Path(output)
    if output.exists():
        raise FileExistsError(output)
    scores=json.loads(score_path.read_text())
    if any(v.get('split')!='train' for v in scores['sources']):
        raise ValueError('Appearance selection must not consume reserved photographs')
    inspection=json.loads((score_path.parent/'renders/inspection.json').read_text())
    expected=next((v for v in inspection['inputs'] if v['published_file']=='worlds/'+world_id+'.ply'),None)
    if expected is None or digest(source)!=expected['sha256']:
        raise ValueError('The fitted appearance gain does not belong to this exact field')
    gain=np.asarray(scores['worlds'][world_id]['shared_rgb_gain'],float)
    if gain.shape!=(3,) or not np.isfinite(gain).all() or np.any(gain<.5) or np.any(gain>2):
        raise ValueError('Use a bounded shared RGB gain')
    started=time.monotonic();rows,names=read_ply(source)
    if any(n.startswith('f_rest_') for n in names):
        raise ValueError('Only SH0 appearance correction is implemented')
    cols=[names.index('f_dc_'+str(i)) for i in range(3)]
    kept=[i for i in range(len(names)) if i not in cols]
    output.mkdir(parents=True)
    destination=output/'street.ply'
    header=('ply\nformat binary_little_endian 1.0\nelement vertex '+str(len(rows))+'\n'+''.join('property float '+n+'\n' for n in names)+'end_header\n')
    clipped=0
    with destination.open('xb') as stream:
        stream.write(header.encode('ascii'))
        for start in range(0,len(rows),65536):
            block=np.array(rows[start:start+65536],copy=True)
            rgb=np.clip(.5+.28209479177387814*block[:,cols],0,1)
            corrected=rgb*gain
            clipped+=int(np.count_nonzero(np.any(corrected>1,axis=1)))
            block[:,cols]=(np.clip(corrected,0,1)-.5)/.28209479177387814
            if not np.array_equal(block[:,kept],rows[start:start+len(block),kept]):
                raise AssertionError('Appearance correction changed geometry or opacity')
            stream.write(block.astype('<f4',copy=False).tobytes())
    receipt={'source_sha256':digest(source),'score_sha256':digest(score_path),'output_sha256':digest(destination),
             'shared_rgb_gain':gain.tolist(),'vertices':len(rows),'clipped_highlight_vertices':clipped,
             'seconds':time.monotonic()-started,'preserved':'All non-color float32 values, point order and count byte-identical.',
             'scope':'One RGB gain fitted jointly on original conditioning cameras; no heldout input; no geometry optimization or per-view color changes.'}
    save(output/'receipt.json',receipt)
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('scores',type=Path);parser.add_argument('world_id');parser.add_argument('output',type=Path)
    a=parser.parse_args();print(json.dumps(correct(a.source,a.scores,a.world_id,a.output)))
