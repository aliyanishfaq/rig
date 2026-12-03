# Processing adapter

`prepare(job_dir, inputs, options, emit)` consumes exactly six named uploads and
returns an absolute prepared-manifest path. `publish_and_render(...)` publishes
a self-contained replay and an MP4 from the new provider field. Stage events use
`emit(name, status, detail)`. Completed stages retain byte hashes and refuse to
reuse changed inputs, outputs, calibration or implementation.

The supported input is the calibrated physical 2026 Model 3 rig. Original H.264
files must preserve creation timestamps, monotonically timed frames and Tesla
SEI speed/heading metadata. Actual image exposures retain their own timestamps;
virtual playback cameras evaluate the integrated motion on a common clock. A
missing-telemetry recording is accepted only when multi-camera optical flow
supports a stationary car. Moving videos without usable motion metadata fail
explicitly. This does not implement arbitrary-camera or arbitrary-video SLAM.

The static provider completes the street after traffic masking. A parallel
`prepare_traffic(job_dir, prepared_manifest, options, emit)` stage independently
rectifies 2 Hz actual exposures, detects vehicles, associates silhouettes with
appearance and optical flow, fits metric vehicle bounds and derives heading
from measured world motion. The provider's prepared manifest stays immutable.
`options['traffic_manifest']` supplies the resulting actor manifest to publication.

The recording Tesla and accepted traffic use complete detailed licensed meshes.
Pinned SigLIP source-crop classification chooses body style, and source pixels
fit paint color. The class mesh supplies unseen surfaces; Asset Harvester is not
required. The fit rejects weak motion, gaps, clipped ground contacts, excessive
range noise and tracks explained by a static object. Only measured time support
is rendered. Rejected candidates and their reasons remain in the private traffic
receipt. Heavy articulated trucks and missing ground support can remain
unresolved; the fast fitter does not substitute a cab fragment for a full semi.
It does not claim all traffic is recovered or automatic identity across cameras.

Static preparation
It removes all *detected* people, bicycles and motor vehicles, including parked
cars, using Mask R-CNN, generous normalized silhouette/box/shadow margins,
rectification-validity masks and the projected opaque ego exterior. Missing
detections and generated replacement traffic remain possible limitations. It
does not reuse manually selected traffic tracks or claim automatic Harvester
heading selection. The licensed Tesla mesh is a reusable body prior; its motion
comes entirely from the new upload. No prior fitted street or movie is reused.
Views with less than 0.5% usable static pixels after the provider's exact 16:9
center crop are recorded as rejected rather than sent as wholly unconditioned
images. Full-image and cropped support fractions are both preserved. All six roles must retain at least
one usable view. The provider receives the resulting variable-length list.

Dependencies are explicit. Options take precedence over these environment
variables and defaults, relative to `project_root`:

| Option / environment | Default |
| --- | --- |
| `python` / `RIG_PIPELINE_PYTHON` | `data/tools/reconstruction-venv/bin/python` |
| `lenses` / `RIG_PIPELINE_LENSES` | `data/reconstruction/alignment-002/rig-opencv/model` |
| `mounts` / `RIG_PIPELINE_MOUNTS` | `data/reconstruction/photometric-001/training-input/cameras.json` |
| `ego_asset` / `RIG_PIPELINE_EGO_ASSET` | `data/assets/pipeline/tesla-model3-highland.glb` |
| `credits` / `RIG_PIPELINE_CREDITS` | `data/assets/pipeline/CREDITS.md` |
| `vendor` / `RIG_PIPELINE_VENDOR` | `data/assets/pipeline/vendor` |
| `traffic_assets` / `RIG_PIPELINE_TRAFFIC_ASSETS` | `data/assets/pipeline/traffic` |
| `chrome` / `RIG_PIPELINE_CHROME` | Installed Playwright headless shell, otherwise Google Chrome |
| `node` / `RIG_PIPELINE_NODE` | `node` on PATH |

`preflight(options)` checks files, executables and Python module availability
without importing heavy runtimes together. Numerical preparation and mask
inference run in separate processes because COLMAP and PyTorch conflict on
this Mac. Published artifacts copy all dependency bytes into the job; no public
asset symlinks point into uploads, provider state or credentials.

Movie capture launches a private headless Chromium profile and controls it over
an inherited DevTools pipe. It loads this job's persistent splats and textured
mesh, explicitly sets each simulation time, awaits Spark's manual depth sort,
and exports the canvas as lossless PNG frames for ffmpeg. This avoids browser
compositor screenshot synchronization; all 49 frames in a paired 2-second test
had identical decoded RGB, while render time fell from 11.26 s to 4.10 s. This
isolated benchmark does not establish the full pipeline's runtime. The default is 1280×720,
24 fps. `render_width`, `render_height` and `render_fps` can override it. Hardware
WebGL is required by default; an unexpected software fallback fails explicitly.
Set `RIG_RENDER_BACKEND=swiftshader` to select software rendering intentionally,
as the Linux container does. Its runtime can differ substantially from hardware
rendering. No Lambda provisioning or hosted video-generation substitute is used.
The receipt records every ego/camera pose and the actual renderer.
It also records visible traffic poses and uses the interactive viewer's 3 ms
boundary policy. All street variants share identical actor assets and tracks.
Preview publication uses `options['publication_name']='preview'` under
`artifacts/preview`; final publication omits the option and uses `artifacts/`.
Parallel numerical stages accept `options['cancel_event']`, a threading Event;
cancellation terminates only the subprocess group created for that stage.

Traffic inference requires prefetched `google/siglip-base-patch16-224` revision
`7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed`, Transformers, SentencePiece and
protobuf in the geometry environment. It uses local files only per job.
`normalize_assets.mjs PROJECT INPUT_GLB OUTPUT_GLB` prepares the pinned common
CC0 library once, decoding compressed geometry and replacing compressed texture
maps with material factors while retaining detailed parts and closed surfaces.

Photographic traffic paint is decoded from sRGB bytes into normalized linear
glTF factors after export, without uint8 factor quantization. Mask-supported
lower-central body patches exclude typical lamp locations without suppressing
red vehicle paint. Outer lamp lenses retain red or white emission; windows and
neutral reflectors keep their own materials. `appearance.recolor_traffic` can
create a separate appearance-only manifest with identical accepted trajectories
and binary geometry after a benchmark, without mutating its evidence.

Focused checks:

```sh
PYTHONPATH=rig-pipeline data/tools/reconstruction-venv/bin/python \
  -m unittest discover -s rig-pipeline/tests -p test_processing.py
```

The API environment also discovers these tests; the numerical mask tests
are skipped when NumPy/OpenCV are absent there. Run the command above to exercise
all fourteen with the configured geometry environment. POSIX tests verify that
timeouts, cancellation events and nonzero worker exits remove owned children.
Traffic tests preserve actual exposure offsets, verify measured heading and
reject unsupported gaps and stationary heading assumptions.
