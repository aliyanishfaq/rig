"""Run local learned depth as a temporal diagnostic, retaining camera-local coordinates.

Outputs relative inverse depth, not metric geometry, a fused rig, or object tracks.
"""
import argparse
import json
import os
from pathlib import Path
import time
import numpy as np
from PIL import Image
from sequence import ROOT


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('sequence',type=Path)
    parser.add_argument('--stride',type=int,default=2)
    parser.add_argument('--width',type=int,default=320)
    args=parser.parse_args()
    if args.stride<1 or args.width<64:raise ValueError('Invalid sampling settings')
    os.environ.setdefault('HF_HOME',str(ROOT/'data/models/huggingface'))
    os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY','1')
    import torch
    from transformers import AutoImageProcessor,AutoModelForDepthEstimation
    if not torch.backends.mps.is_available():raise RuntimeError('Apple MPS GPU is unavailable')
    torch.mps.set_per_process_memory_fraction(0.3)
    model_id='depth-anything/Depth-Anything-V2-Small-hf'
    processor=AutoImageProcessor.from_pretrained(model_id,use_fast=False)
    model=AutoModelForDepthEstimation.from_pretrained(model_id,use_safetensors=True).to('mps').eval()
    sequence=json.loads((args.sequence/'sequence.json').read_text())
    output=args.sequence/'depth-preview';output.mkdir(exist_ok=False)
    report={'schema_version':1,'status':'processing','model':model_id,'model_revision':getattr(model.config,'_commit_hash',None),
        'device':'mps','duration_seconds':sequence['duration_seconds'],'sample_rate':sequence['sample_rate']/args.stride,
        'representation':'independent_camera_relative_depth_sequence',
        'calibrated':False,'metric_scale':False,'cameras':{},
        'limitations':['Camera views are separate; no shared world alignment.',
            'Depth is learned relative inverse depth; shape and scale can be wrong.',
            'Frames have no object identities or temporal geometry constraint.',
            'Unobserved surfaces are absent. Far-away viewpoints reveal holes.',
            'The initial preview uses assumed pinhole projection, including for distorted lenses.']}
    manifest_path=output/'manifest.json'
    started=time.monotonic();total=0
    for camera,details in sequence['cameras'].items():
        folder=output/camera;folder.mkdir()
        frames=[];percentiles=[];elapsed=[]
        for sample in details['samples'][::args.stride]:
            image=Image.open(args.sequence/sample['image']).convert('RGB')
            image.thumbnail((args.width,args.width))
            width,height=image.size
            tick=time.monotonic()
            inputs=processor(images=image,return_tensors='pt').to('mps')
            with torch.inference_mode():
                prediction=model(**inputs).predicted_depth
                resized=torch.nn.functional.interpolate(prediction.unsqueeze(1),size=(height,width),mode='bilinear',align_corners=False)
                values=resized[0,0].cpu().numpy().astype('<f4')
            elapsed.append(time.monotonic()-tick)
            if not np.isfinite(values).all():raise RuntimeError('Non-finite depth output')
            stem=f"{sample['sample_id']:06d}"
            values.tofile(folder/(stem+'.depth'))
            image.save(folder/(stem+'.jpg'),quality=90)
            percentiles.extend(np.percentile(values,[2,98]).tolist())
            frames.append({'sample_id':sample['sample_id'],'time_seconds':sample['time_seconds'],
                'depth':camera+'/'+stem+'.depth','image':camera+'/'+stem+'.jpg',
                'source_image':sample['image'],'width':width,'height':height})
            total+=1
            if len(frames)%10==0:print(camera,len(frames),'frames',round(elapsed[-1],3),'s/frame',flush=True)
        report['cameras'][camera]={'frames':frames,
            'inverse_depth_range':[min(percentiles),max(percentiles)],
            'projection_focal_pixels':width*1.2,'projection_basis':'assumed_for_diagnostic_not_calibrated',
            'mean_inference_seconds':float(np.mean(elapsed))}
        manifest_path.write_text(json.dumps(report,indent=2)+'\n')
    report.update(status='ready',frames_processed=total,elapsed_seconds=time.monotonic()-started)
    manifest_path.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='cameras'},indent=2),flush=True)


if __name__=='__main__':main()
