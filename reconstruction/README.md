# Moving reconstruction experiments

The November 23 pilot at `/world` plays a textured street with vehicle tracks through
12 seconds of footage. The orbit camera can follow a vehicle or move freely while paused.
The right-hand panel shows the same 8 Hz images used for detection. Earlier prototypes
are available at `/world/points` and `/depth`.

## Cross-event initialization benchmark

The first two controls use complete six-camera clips from recording sessions 005 and 010.
We excluded the sessions used by earlier pilots. From the remaining continuous sessions
with at least 20 indexed segments, we chose the earliest and latest and took the middle
segment of each before inspecting its frames. Both clips are from the same physical car.
Route independence is unknown.

The unchanged SegFormer, SuperPoint and LightGlue pipeline sampled the first eight
common seconds of each clip at one instant per second (48 images per event). Measurements
below count registered images in the largest connected sparse map. Cameras registered
in separate maps cannot contribute to one replay.

| Clip | Motion from vehicle telemetry | Registered images | Cameras present | Instants with all six |
| --- | --- | ---: | ---: | ---: |
| 0046 | 66.6 m of travel, 58° turn | 22/48 | 5/6 | 0/8 |
| 0170 | Stopped | 16/48 | 2/6 | 0/8 |

Both events failed to initialize a complete six-camera map. These counts describe
initial pose coverage. They provide no measurement of novel-view quality or metric
accuracy. Keep these as development regression cases and reserve additional whole drives
for evaluating later changes.

Run the same coverage calculation on any completed learned-matching and mapping runs:

```sh
data/tools/reconstruction-venv/bin/python reconstruction/evaluate_initialization.py \
  data/reconstruction/transfer-baseline-0046 data/reconstruction/transfer-baseline-0170
```

## Reproduce locally

All generated footage, model weights, environments, and reports stay under ignored
`data/`. Local scripts open source recordings read-only.

```sh
python3 -m venv data/tools/reconstruction-venv
data/tools/reconstruction-venv/bin/python -m pip install -r reconstruction/requirements.txt
python3 reconstruction/prepare_sequence.py --segment segment-0183
data/tools/reconstruction-venv/bin/python reconstruction/geometry_probe.py data/reconstruction/dynamic-pilot-001
data/tools/reconstruction-venv/bin/python reconstruction/estimate_depth.py data/reconstruction/dynamic-pilot-001
cd viewer
npm ci
python3 server.py --open
```

Each output directory must be new; existing results are never overwritten. Pass a
new `--name` to extraction and the corresponding directory to later steps when rerunning.
The viewer currently serves the first pilot at its fixed local path.

`prepare_sequence.py` selects common nominal times and records actual presentation
timestamps, source identities, hashes, and decode warnings. Second-resolution MP4
metadata does not establish exposure-level synchronization. Camera labels for this
pilot are recovered and visually inferred.

`geometry_probe.py` tests whether sampled views connect using CPU COLMAP. Lens models
are hypotheses, moving actors are not masked, and metric scale is unknown. Its
outputs must pass validation before use as camera calibration.

`estimate_depth.py` uses Depth Anything V2 Small on Apple MPS. It retains raw relative
inverse depth and corresponding RGB images. The browser displays camera-local colored
points with assumed pinhole projection and fixed normalization per camera sequence.
Samples are independent, so shape flicker, arbitrary scale, lens distortion, and holes
at unseen surfaces are expected. The 2.5 samples/second preview is not full video rate.

## Observed results

- Input: 12 seconds; 360 extracted frames across six cameras.
- Geometry probe: 72 images; largest model registered 18 images from two cameras.
  This fails the all-camera alignment gate.
- MPS depth run: 180 frames in 6.16 seconds after model loading on this Mac.
- Viewer: playback, scrub, pause, frame stepping, camera selection, orbit, pan,
  zoom, and original-image comparison.
- Private reports: `data/reconstruction/dynamic-pilot-001/sequence.json`,
  `geometry-probe/report.json`, and `depth-preview/manifest.json`.

## Next gate

Recover and validate a shared camera rig and trajectory using a longer translating
sequence, moving-object masks, appropriate lens models, held-out reprojection checks,
and fixed relative-camera constraints. Then estimate dynamic object tracks and
train/export background and moving representations.

DriveStudio/OmniRe and NVIDIA InstantNuRec are candidates for the later dynamic stage.
Their calibrated driving-data contracts and NVIDIA/CUDA components need evaluation;
neither has been run against this archive. A Tesla adapter is not implemented yet.

Local Mac first. Lambda, Modal, and Baseten credits are fallback options. No remote
job or upload has been authorized; obtain approval for a destination and capped run
before using them.

## Sources

- https://github.com/ziyc/drivestudio
- https://github.com/NVIDIA/instant-nurec
- https://colmap.github.io/rigs.html
- https://huggingface.co/depth-anything/Depth-Anything-V2-Small-hf

## Check sampling

```sh
PYTHONPATH=reconstruction python3 -m unittest discover -s reconstruction/tests
```

## Calibration continuation

Vehicle: 2026 Tesla Model 3 (user-confirmed). No measured intrinsics, camera
positions, or scale have been supplied. Manufacturer camera locations are a
sanity check, not calibration values:
https://www.tesla.com/ownersmanual/model3/en_us/GUID-682FF4A7-D083-4C95-925A-5EE3752F4865.html

`mask_static.py` uses SegFormer Cityscapes on MPS to exclude sky, people, and
vehicles from features, with a conservative boundary margin. This includes parked
vehicles and can miss actors; masks are approximate. Originals are never edited.
`geometry_metrics.py` reports camera-pair connections and changes in same-time
relative camera poses. Low reprojection error alone is not a calibration pass.

```sh
python3 reconstruction/prepare_sequence.py --segment segment-0183 --offset 2 --duration 30 --fps 2 --width 1448 --name alignment-002
data/tools/reconstruction-venv/bin/python reconstruction/mask_static.py data/reconstruction/alignment-002
data/tools/reconstruction-venv/bin/python reconstruction/geometry_probe.py data/reconstruction/alignment-002 --stride 2 --masked --features 8192 --width 1448
```

The turning sequence is `segment-0185`, offset 12 seconds, duration 30 seconds.
Its left-pillar recovery is missing. `--allow-partial` permits using the five
available cameras for calibration, retaining the missing-camera list in provenance.

Learned matching uses a separate environment because importing PyTorch and the
installed COLMAP binary into one process triggers an OpenMP runtime conflict.
No duplicate-runtime safety override is used. SuperPoint/LightGlue operate on
bounded image pairs on MPS; COLMAP verification and mapping run in a separate
CPU process. The feature matcher excludes masked coordinates and uses all nine
layers with adaptive pruning disabled to avoid excessive MPS shape recompilation.

```sh
python3 -m venv data/tools/matching-venv
data/tools/matching-venv/bin/python -m pip install -r reconstruction/requirements-matching.txt
data/tools/matching-venv/bin/python reconstruction/learned_matches.py data/reconstruction/alignment-002
data/tools/reconstruction-venv/bin/python reconstruction/map_learned.py data/reconstruction/alignment-002
```

`multiview_probe.py` is an independent DA3 pose/depth diagnostic, using the core
network without optional COLMAP export or CUDA Gaussian rendering imports. The
source checkout is `ByteDance-Seed/Depth-Anything-3` at
`3d835ec1a5802d64a8b8b15f817a1ab54809bfe4`, installed editable with `--no-deps`
after `requirements-joint-core.txt`. Shared checkpoint parameter aliases are
restored from actual shared model tensors, then loaded strictly. Geometry is
saved to NPZ and checked against static image correspondences by
`validate_joint.py`. Model weights and revisions are recorded under ignored data.
These runs are hypotheses, not accepted camera calibrations. The full upstream
application dependencies and its CLI are not installed by the minimal-core setup.

An 18-view, 504-pixel DA3-Large run caused substantial system memory pressure and
was stopped without an accepted result. Subsequent joint and matching scripts cap
MPS allocation at 30% of total memory. The earlier 336-pixel joint predictions
completed locally but failed the correspondence and rigid-camera checks.

All generated experiment reports, including failed or interrupted attempts, live
under `data/reconstruction/`. These initial experiments ran on the Mac.


## Shared-scene prototype results

The masked 30-second SIFT run connected 72/180 images from five cameras. The
turning sequence connected four cameras, including the right pillar, but remained
insufficient as calibration. The all-fisheye initialization and guided-SIFT variants
did not improve the full rig. The learned matcher connected **169/180 images across
all six cameras**, producing **22,048 sparse landmarks** on the Mac.

For the provisional viewer, a 12-second middle interval was selected because the
unconstrained solution drifts badly outside it. A fixed-rig fit over 78 images
refines OPENCV lenses (fisheye rear) and retains 95.9% of its initial points.
It fails the preset refinement check: 70.9% of withheld observations fall within
3 pixels, below the required 80%. Median withheld error is 1.87 pixels and p90 is
4.77 pixels at source resolution. These observations were excluded from rig
refinement but were used in the initial sparse reconstruction; this is not an
independent camera-calibration benchmark. The check was not relaxed after failure.

`build_world_preview.py` explicitly exports that rejected calibration as a
**diagnostic visualization**, retaining the failed status in its manifest and UI.
Relative per-frame depth is fitted to sparse camera-Z anchors, with a separate
withheld depth check. Twenty-two of 78 camera/frame depth fits were rejected;
their geometry is omitted, while all six camera poses remain available. The
background contains 38,963 averaged voxels supported by at least two source
images. Traffic is displayed as per-frame colored points at 1 Hz, without tracked
identities, inferred hidden surfaces, temporal interpolation, or metric scale.
This is not the requested finished GTA-style replay.

```sh
data/tools/reconstruction-venv/bin/python reconstruction/refine_rig.py data/reconstruction/alignment-002 --name rig-opencv --intrinsics opencv
# The command intentionally exits with an error when its calibration check fails.
data/tools/reconstruction-venv/bin/python reconstruction/estimate_depth.py data/reconstruction/alignment-002
data/tools/reconstruction-venv/bin/python reconstruction/mask_static.py data/reconstruction/alignment-002 --name world-semantics --start 9 --end 21 --stride 2 --labels
data/tools/reconstruction-venv/bin/python reconstruction/build_world_preview.py data/reconstruction/alignment-002
```

Next work should improve camera/time calibration and validate it on additional
sequences before spending on a dense dynamic scene model. Larger joint-model
batches hit a local memory limit; bounded pairwise matching succeeded locally.


## Tracked street replay

The pilot samples the full six-camera recording at 8 Hz from 0 through 12 seconds inclusive.
Mask R-CNN produced 1,197 retained vehicle detections across 582 frames. Assignment compares
optical flow, bounding-box motion and masked appearance. IDs can fragment when a car is
occluded. Cross-camera associations additionally require geometric agreement.

The road texture projects image pixels classified as road onto a plane fitted from 2,743
static landmarks. The other static patches use relative depth fitted to sparse landmarks.
The viewer omits poorly supported depth patches and sky. Occluded surfaces, seams,
vehicle silhouettes and distant facades remain approximate.

The 3D export contains 43 track fragments and 688 estimated poses. Of these tracks, 20
use a cutout, 20 have depth on the observed side, and three have a volume estimated
from silhouettes seen at different angles. Vehicle 027 appears in the right pillar and
right repeater feeds. Its estimated heading spans about 56 degrees. Its 3D silhouette
had 0.826 median intersection over union on six withheld masks. Two camera photographs
texture 21.5% of its estimated surface. Unobserved faces are grey. The viewer interpolates
position and supported yaw between observations, with a maximum gap set by the exporter.

The displayed geometry uses the original rigid fit (70.9% within 3 pixels on the
reserved set). Correcting exposure timing and rolling shutter raised this to 71.6%,
below the 80% gate. In a separate turning sequence, the frozen rig predicted 24 of
124 later right-pillar corner locations within 3 pixels (median 6.80 pixels).
Two additional complete turns supplied 651 right-pillar and 388 left-pillar checks.
Refitting the right sensor on the 651 observations improved the independent turn to
30/124 but reduced the original rig score to 61.3%, so the published rig stays fixed. The reserved landmarks participated in the initial sparse solve. Scale
comes from wheel-speed integration and estimated camera travel. Six held-out one-second
intervals had mean absolute travel-distance error of 0.04 m. Withholding 130 inferred
vehicle ground contacts gave median disagreement of 0.52 m and a 90th percentile of
3.62 m. The vehicle comparison uses image-derived positions as its reference.

To reproduce after preparing the calibration and depth assets above, install
`reconstruction/requirements-vehicles.txt` in the reconstruction environment. The commands
below use fresh output directories. The publisher switches the viewer to the resulting
bundle only after validating the geometry, time window and camera references.

```sh
source data/tools/reconstruction-venv/bin/activate
scene_dir=data/reconstruction/alignment-002
traffic_dir=data/reconstruction/traffic-rebuild
python reconstruction/prepare_sequence.py --segment segment-0183 --name traffic-rebuild --offset 11 --duration 12.125 --fps 8 --width 960
python reconstruction/car_detections.py "$traffic_dir"
python reconstruction/track_cars.py "$traffic_dir"
python reconstruction/validate_car_tracks.py "$traffic_dir"
python reconstruction/export_traffic.py "$scene_dir" "$traffic_dir/tracks.json" "$scene_dir/rebuild/tracks"
python reconstruction/static_surfaces.py "$scene_dir" --output "$scene_dir/rebuild/surfaces"
python reconstruction/publish_replay.py "$scene_dir" --surfaces "$scene_dir/rebuild/surfaces" --tracks "$scene_dir/rebuild/tracks" --observations "$traffic_dir/tracks.json" --name rebuilt
```

## Higher-resolution cloud comparison

A Lambda A100 ran DA3-Large-1.1 inference on 18 extracted JPEGs at 504-pixel
processing resolution. The local 336-pixel baseline and the cloud run used the
same checkpoint revision and frame hashes. On 144 static cross-camera matches
with positive depth in all compared models, median error at source resolution
fell from 117.2 to 37.5 pixels. Across 78 same-camera matches at different times,
median error increased from 287.3 to 847.9 pixels. None of the 161 attempted
cross-camera matches landed within three source pixels on the 504 run. These
correspondence sets differ from the 4,862 observations in the rigid calibration check.

Inference and export took 2.94 seconds; PyTorch reported 4.65 GiB peak GPU allocation.
The cloud prediction is saved separately from the published replay. The source-frame
comparison is in `data/reconstruction/alignment-002/lambda-control/comparison.json`.
