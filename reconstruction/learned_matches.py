"""Bounded two-image matching on Apple MPS with static-scene feature masks."""
import argparse
import json
import os
from pathlib import Path
import time
import numpy as np
from PIL import Image
from sequence import ROOT

NEIGHBORS = {frozenset(pair) for pair in [('front','left_pillar'), ('front','right_pillar'),
    ('left_pillar','left_repeater'), ('right_pillar','right_repeater'),
    ('back','left_repeater'), ('back','right_repeater')]}


def candidate_pairs(frames):
    for first, a in enumerate(frames):
        for second in range(first+1, len(frames)):
            b = frames[second]
            delta = abs(a['time_seconds']-b['time_seconds'])
            if a['camera'] == b['camera'] and delta <= 4:
                yield first, second
            elif frozenset((a['camera'], b['camera'])) in NEIGHBORS and delta <= 3:
                yield first, second


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    args = parser.parse_args()
    os.environ.setdefault('TORCH_HOME', str(ROOT/'data/models/torch'))
    import torch
    from lightglue import LightGlue, SuperPoint
    from lightglue.utils import load_image
    if not torch.backends.mps.is_available():
        raise RuntimeError('Apple MPS is unavailable')
    torch.set_num_threads(4)
    torch.mps.set_per_process_memory_fraction(0.3)
    sequence = json.loads((args.sequence/'sequence.json').read_text())
    frames = [dict(sample, camera=camera) for camera, details in sequence['cameras'].items()
              for sample in details['samples'][::2]]
    output = args.sequence/'learned-matches'
    output.mkdir(exist_ok=False)
    (output/'features').mkdir()
    (output/'matches').mkdir()
    extractor = SuperPoint(max_num_keypoints=4096).eval().to('mps')
    matcher = LightGlue(features='superpoint', flash=False, width_confidence=-1, depth_confidence=-1).eval().to('mps')
    started = time.monotonic()
    features = []
    with torch.inference_mode():
        for index, frame in enumerate(frames):
            image = load_image(str(args.sequence/frame['image'])).to('mps')
            feature = extractor.extract(image, resize=1024)
            points = feature['keypoints'][0].cpu().numpy()
            mask = np.asarray(Image.open(args.sequence/'masks'/frame['camera']/(Path(frame['image']).name+'.png')))
            x = np.clip(np.rint(points[:,0]).astype(int), 0, mask.shape[1]-1)
            y = np.clip(np.rint(points[:,1]).astype(int), 0, mask.shape[0]-1)
            keep = np.flatnonzero(mask[y,x] > 0)
            scores = feature['keypoint_scores'][0].cpu().numpy()
            keep = keep[np.argsort(scores[keep])[-1536:]]
            feature = {key: (value[:,keep] if key in {'keypoints','keypoint_scores','descriptors'} else value).cpu()
                       for key,value in feature.items()}
            features.append(feature)
            np.savez_compressed(output/'features'/f'{index:04d}.npz', keypoints=feature['keypoints'][0].numpy())
            if index % 30 == 0:
                print('features', index, '/', len(frames), flush=True)
        pairs = list(candidate_pairs(frames))
        report = {'status':'matching', 'extractor':'SuperPoint', 'matcher':'LightGlue', 'device':'mps',
                  'max_static_keypoints':1536, 'adaptive_pruning':False, 'frames':frames, 'candidate_pairs':len(pairs), 'pairs_saved':0}
        (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
        for pair_index, (first,second) in enumerate(pairs):
            if min(features[first]['keypoints'].shape[1], features[second]['keypoints'].shape[1]) < 15:
                continue
            inputs = {'image0':{key:value.to('mps') for key,value in features[first].items()},
                      'image1':{key:value.to('mps') for key,value in features[second].items()}}
            matches = matcher(inputs)['matches'][0].cpu().numpy().astype(np.uint32)
            if len(matches) >= 15:
                np.save(output/'matches'/f'{first:04d}-{second:04d}.npy',matches)
                report['pairs_saved'] += 1
            if pair_index % 100 == 0:
                print('pairs', pair_index, '/', len(pairs), 'saved', report['pairs_saved'], flush=True)
        report.update(status='ready_for_geometric_verification', elapsed_seconds=time.monotonic()-started)
        (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
        print('Done', report['pairs_saved'], 'pairs', report['elapsed_seconds'], 'seconds', flush=True)


if __name__ == '__main__':
    main()
