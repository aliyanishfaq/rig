"""Estimate joint multi-view geometry on MPS or CUDA; predictions require validation.

Load the core network directly: upstream's high-level export API imports COLMAP,
whose OpenMP runtime conflicts with PyTorch on this Mac. No runtime safety bypass
or model-code patch is used. CUDA-only Gaussian rendering is not invoked.
"""
import argparse
import json
import os
from pathlib import Path
import time
from sequence import ROOT, CAMERAS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('sequence', type=Path)
    parser.add_argument('--model', default='depth-anything/DA3-SMALL')
    parser.add_argument('--name', default='joint-depth-small')
    parser.add_argument('--device', choices=('mps', 'cuda'), default='mps')
    parser.add_argument('--revision', help='Hugging Face checkpoint commit')
    parser.add_argument('--samples', type=int, nargs='+', default=[0, 10, 20])
    parser.add_argument('--resolution', type=int, default=336)
    args = parser.parse_args()
    if Path(args.name).name != args.name or args.name in {'.', '..'}:
        raise ValueError('Output name must be a directory name')
    os.environ.setdefault('HF_HOME', str(ROOT / 'data/models/huggingface'))
    os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY', '1')
    import numpy as np
    import torch
    from huggingface_hub import hf_hub_download
    from safetensors.torch import load_file
    from depth_anything_3.cfg import create_object, load_config
    from depth_anything_3.registry import MODEL_REGISTRY
    from depth_anything_3.utils.io.input_processor import InputProcessor
    if args.device == 'mps':
        if not torch.backends.mps.is_available():
            raise RuntimeError('Apple MPS unavailable')
        # Bound this experiment so an oversized batch fails instead of exhausting the Mac.
        torch.mps.set_per_process_memory_fraction(0.3)
    elif not torch.cuda.is_available():
        raise RuntimeError('CUDA unavailable')
    config_path = hf_hub_download(args.model, 'config.json', revision=args.revision)
    config = json.loads(Path(config_path).read_text())
    weights_path = hf_hub_download(args.model, 'model.safetensors', revision=args.revision)
    model = create_object(load_config(MODEL_REGISTRY[config['model_name']]))
    weights = load_file(weights_path)
    if not all(key.startswith('model.') for key in weights):
        raise ValueError('Unexpected checkpoint parameter namespace')
    state = {key[len('model.'):]: value for key, value in weights.items()}
    # Safetensors stores shared LayerNorm tensors once; restore only verified aliases.
    parameters = model.state_dict(keep_vars=True)
    aliases = {id(parameter): name for name, parameter in parameters.items() if name in state}
    for name, parameter in parameters.items():
        if name not in state and id(parameter) in aliases:
            state[name] = state[aliases[id(parameter)]]
    model.load_state_dict(state, strict=True)
    del state
    del weights
    model = model.to(args.device).eval()
    sequence = json.loads((args.sequence / 'sequence.json').read_text())
    frames = [dict(sequence['cameras'][camera]['samples'][index], camera=camera)
              for index in args.samples for camera in CAMERAS if camera in sequence['cameras']]
    images = [str(args.sequence / frame['image']) for frame in frames]
    output = args.sequence / args.name
    output.mkdir(exist_ok=False)
    processor = InputProcessor()
    tensors, _, _ = processor(images, process_res=args.resolution, process_res_method='upper_bound_resize')
    started = time.monotonic()
    with torch.inference_mode():
        prediction = model(tensors.unsqueeze(0).to(args.device), ref_view_strategy='saddle_balanced')
    arrays = {key: value[0].detach().cpu().float().numpy() for key, value in prediction.items()
              if isinstance(value, torch.Tensor)}
    if not all(np.isfinite(value).all() for value in arrays.values()):
        raise RuntimeError('Model produced non-finite geometry')
    np.savez_compressed(output / 'prediction.npz', **arrays)
    report = {'status': 'predicted_not_validated', 'model': args.model,
              'model_revision': Path(weights_path).parent.name,
              'device': args.device, 'elapsed_seconds': time.monotonic()-started,
              'resolution': args.resolution, 'frames': frames,
              'tensor_shapes': {key: list(value.shape) for key, value in arrays.items()},
              'limitations': ['No fixed rig or dynamic-object constraint was applied.',
                             'Predicted poses and depths require independent geometric validation.',
                             'Scale is arbitrary and unseen surfaces are not recovered.']}
    if args.device == 'cuda':
        report['gpu_name'] = torch.cuda.get_device_name()
        report['peak_gpu_memory_bytes'] = torch.cuda.max_memory_allocated()
    (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({key: value for key,value in report.items() if key != 'frames'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
