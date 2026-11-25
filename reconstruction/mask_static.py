"""Exclude sky and potentially moving actors from calibration features locally."""
import argparse
import json
import os
from pathlib import Path
import time
import numpy as np
from PIL import Image, ImageFilter
from sequence import ROOT

MODEL = 'nvidia/segformer-b0-finetuned-cityscapes-1024-1024'
EXCLUDED = {'sky', 'person', 'rider', 'car', 'truck', 'bus', 'train', 'motorcycle', 'bicycle'}


def static_mask(labels, excluded_ids):
    """Dilate exclusions to avoid features straddling uncertain actor boundaries."""
    excluded = Image.fromarray(np.isin(labels, excluded_ids).astype('uint8') * 255)
    excluded = np.asarray(excluded.filter(ImageFilter.MaxFilter(11)))
    return np.where(excluded, 0, 255).astype('uint8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    parser.add_argument('--name', default='masks')
    parser.add_argument('--start', type=float, default=0)
    parser.add_argument('--end', type=float, default=float('inf'))
    parser.add_argument('--stride', type=int, default=1)
    parser.add_argument('--labels', action='store_true')
    args = parser.parse_args()
    os.environ.setdefault('HF_HOME', str(ROOT / 'data/models/huggingface'))
    os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY', '1')
    import torch
    from transformers import AutoImageProcessor, SegformerForSemanticSegmentation
    if not torch.backends.mps.is_available():
        raise RuntimeError('Apple MPS is unavailable')
    torch.mps.set_per_process_memory_fraction(0.3)
    processor = AutoImageProcessor.from_pretrained(MODEL, use_fast=False)
    model = SegformerForSemanticSegmentation.from_pretrained(MODEL, use_safetensors=True).to('mps').eval()
    excluded_ids = [int(key) for key, value in model.config.id2label.items() if value in EXCLUDED]
    if len(excluded_ids) != len(EXCLUDED):
        raise ValueError('Model label map differs from expected Cityscapes classes')
    sequence = json.loads((args.sequence / 'sequence.json').read_text())
    if Path(args.name).name != args.name or args.name in {'.', '..'} or args.stride < 1:
        raise ValueError('Invalid output name or stride')
    output = args.sequence / args.name
    output.mkdir(exist_ok=False)
    started = time.monotonic()
    report = {'model': MODEL, 'revision': model.config._commit_hash, 'device': 'mps',
              'excluded_classes': sorted(EXCLUDED), 'frames': [], 'status': 'processing'}
    for camera, details in sequence['cameras'].items():
        (output / camera).mkdir()
        if args.labels:
            (output/'labels'/camera).mkdir(parents=True)
        for sample in details['samples'][::args.stride]:
            if not args.start <= sample['time_seconds'] <= args.end:
                continue
            source = args.sequence / sample['image']
            with Image.open(source) as image:
                image = image.convert('RGB')
                inputs = processor(images=image, size={'height': 512, 'width': 768}, return_tensors='pt').to('mps')
                with torch.inference_mode():
                    logits = model(**inputs).logits
                    logits = torch.nn.functional.interpolate(logits, size=(image.height, image.width), mode='bilinear', align_corners=False)
                    labels = logits.argmax(dim=1)[0].cpu().numpy()
                if args.labels:
                    Image.fromarray(labels.astype('uint8')).save(output/'labels'/camera/(source.name+'.png'))
                mask = static_mask(labels, excluded_ids)
                # Conservative vehicle-body border exclusion; never removes source pixels.
                mask[int(image.height * .93):] = 0
                name = camera + '/' + source.name + '.png'
                Image.fromarray(mask).save(output / name)
                report['frames'].append({'image': sample['image'], 'mask': name, 'retained_fraction': float(np.mean(mask > 0))})
        print(camera, 'masked', len(details['samples']), flush=True)
    report.update(status='ready', elapsed_seconds=time.monotonic() - started)
    (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
