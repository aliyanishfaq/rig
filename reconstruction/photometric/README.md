# Fit a Rig scene to the recordings

The static fitter learns a 3D Gaussian field from a calibrated Rig sequence. Each event produces its own model of the street. The data preparation, optimizer and rendering code are shared between events. The optional vehicle fit follows a reconstructed track and learns the vehicle in its own coordinate system. Both stages use recorded color. The core fit uses the open-source `gsplat` CUDA rasterizer.

## Reproduce the November 23 experiment

The local preparation step expects the calibrated six-camera model, static masks, depth estimates and metric scale under the Rig sequence directory. Use the reconstruction environment for preparation and local scoring. Use a fresh destination for each fit.

```sh
sequence=data/reconstruction/alignment-002
run=data/reconstruction/photometric-example
python reconstruction/photometric/prepare_inputs.py "$sequence" "$run" --hold-samples 22 30 38
```

The selected fit uses the training images, their static and sky masks, the seed and camera matrices. Held-out matrices contain no target image paths. Target images and scoring masks stay local. On an NVIDIA host with CUDA PyTorch, SciPy, NumPy, Pillow, Ninja and gsplat 1.5.3 installed, run the following command from the checkout.

```sh
python reconstruction/photometric/fit.py --bundle "$run/training-input" --output "$run/trained" \
  --steps 12000 --max-seconds 240 --max-gaussians 650000 --seed 43 \
  --sky-masks "$run/training-sky" --sky-weight 0.08
```

The optimizer fits position, scale, orientation, opacity and directional color. New Gaussian primitives are split off where image gradients justify extra detail. Training and seed colors omit the held-out instants. The prior camera calibration and track associations used the full window, so results measure rendering quality conditional on those poses.

To score the exported PNGs on the Mac, run the scorer.

```sh
python reconstruction/photometric/score_views.py "$run" --method "trained=$run/trained/renders" --alpha "trained=$run/trained/alpha" --output "$run/metrics.json"
```

`render_existing.py` takes the published Rig surfaces folder, the camera manifest, and an output folder. It uses ModernGL to render the old static geometry at the same camera matrices. Prior asset construction could use some held-out colors. `score_views.py` also measures a nearest-time copy from the same camera and includes uncovered pixels in the evaluation.

`prepare_actor.py` takes a calibrated sequence, tracked images, published replay, static camera manifest and output folder, plus a track ID with a visual hull. It rectifies actor crops, reserves whole timestamps and seeds a neutral-color hull. `fit_actor.py` fits shape corrections, silhouette and appearance. `render_actor_scene.py` transforms the actor over time and renders both learned fields in one depth-sorted pass. `snapshot.py` exports both fields at an observed instant for free-camera inspection.
