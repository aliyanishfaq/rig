# Standard

Standard is the working baseline: **World Labs Chisel local completion, hosted splat refinement, one source-derived exposure correction, and a fixed spatial handover from the route draft**. Moving vehicles are separate complete assets on recorded or fitted trajectories. The street stays fixed when playback is paused; a new camera renders that same 3D world.

This recipe was selected for its overall quality across the night route, turning clip and stationary daylight event. It still fails in some views. In particular, early parts of the long night route remain soft and streaky, and the fresh turning clip has broken road geometry near 23–24 seconds. These defects remain open in the current baseline.

## Identity and scope

| Item | Accepted value |
| --- | --- |
| Comparison name | Standard |
| API recipe | `standard` |
| Street recipe | `chisel-exposure-handover-v4` |
| Application recipe | `tesla-atlas-traffic-v6` |
| Default quality | `hybrid`: initial world, then local hosted refinement |
| Fast comparison | `fast`: combined drafts without hosted refinement |
| Input | Six synchronized original exterior MP4s from the calibrated physical 2026 Tesla Model 3 |
| Roles | front, back, left pillar, right pillar, left repeater, right repeater |
| Interval | 6–24 seconds; default 24 seconds starting at source second 4 |
| Motion | Tesla SEI speed/heading; source-fitted bounded traffic tracks |
| World representation | Persistent Gaussian field, plus separate reusable vehicle meshes |

The job stores its accepted recipe. Changing the application default must not reinterpret a saved job. Atlas task names identify hosted API operations, not pinned downloadable checkpoints. A saved seed of 42 does not guarantee that a future hosted generation is byte-identical. Request bodies, official schema snapshot, accepted operation IDs, source hashes and output hashes are retained privately for each run.

## Recipe, stage by stage

### 1. Prepare the real observations

Store and hash the six inputs. Read presentation timestamps and telemetry, rectify each lens, and compose each mount with the vehicle pose at that camera's actual exposure. Keep all geometry in metres, with Rig X forward, Y left and Z up. Apply a shared origin translation once to street, cameras and actors. Calibration remains approximate and specific to this physical rig.

Select up to eighteen start/middle/end photographs. Omit fully occluded references. Segment moving traffic, people, ego body and invalid pixels. White mask pixels retain known scene content; black pixels request completion. Reserved camera exposures never become generation or exposure-fitting inputs. A stationary input without telemetry must pass the motion check; unsupported moving footage fails.

### 2. Complete the empty street

Atlas `atlasChisel` receives the calibrated masked photographs at 1280×720, with depth requested and seed 42. The current cleanup policy enables prompt enhancement; save both the requested prompt and provider response. The prompt asks for a coherent street with vehicles, people, shadows and reflections removed while preserving the location, architecture, lane markings, weather and time of day.

Automatic masks and cleanup are fallible: generated vehicles can reappear inside a cleared region. Inspect the actual completed inputs when a car-shaped obstruction appears in the static field.

### 3. Build route and local branches concurrently

The route branch uses `atlasGenerate` with ten cleaned RGBD contexts: front and back at each endpoint, plus one middle exposure from each of the six cameras. Each middle exposure is the usable view nearest the midpoint of the overall exposure-time span; every camera must have one within the larger of 0.25 seconds or 10% of that span. The provider requires all three front/back anchors. Route generation uses trajectory-derived target cameras, followed by draft `posedImages2Splats`.

New Standard executions omit route generation and draft lifting when the existing handover policy selects `full_local_field`. That policy assigns every route Gaussian zero weight, so both preview and final publish the exact exposure-corrected local field. The full eighteen-image cleanup request is unchanged. Execution identity version 3 records this scheduling decision; accepted older executions retain their saved behavior. The unused `route-draft` engineering artifact is omitted, while ordinary replay choices and traffic are unchanged. Cached short-drive and long-drive controls passed byte-equivalence checks; fresh-upload latency and credit savings have not yet been measured.

The local branch uses those six middle camera contexts, supplying their cleaned RGB and calibrated poses to `atlasChisel`; it does not pass their depth as local Chisel conditioning. Center their poses on the mean optical-center position, retaining that translation for export. The local anchor time is the median of the six actual exposure times, and the body position and heading are interpolated at that time. `atlasChisel` generates eighteen views around three centers:

- Two centers one metre forward and backward from the optical-center centroid in the interpolated body heading, with Z set to the approximate body-ground Z plus 1.6 m, pitched down 5°.
- One center 1.5 m left and 2.8 m above the optical-center centroid, pitched down 16°. This height is relative to the centroid, not the body-ground Z.
- Six headings per center, separated by 60°, at 1280×720 and 85° horizontal field of view.

Local generation requests depth, disables prompt enhancement, and uses seed 42. The generated posed RGBD bank feeds both draft and refined `posedImages2Splats`. Hybrid starts refinement as soon as that bank is ready, while the other branches continue. Fast mode omits it. The observed draft outputs contain 524,288 Gaussians; refined outputs in this comparison contain about two million. A requested count alone is not proof of returned capacity.

Every field passes the coordinate-basis check before its positions and covariances are transformed back to the common metric frame. The local centroid is restored exactly once.

### 4. Match exposure once, in 3D

Render the local field into its selected actual training photographs and compare static pixels after mask erosion. Fit one bounded RGB gain shared by the entire local field, every timestamp and every viewpoint. Accept it only with at least four usable views, at least 5% aggregate MAE reduction, and at least 75% of views no worse. Otherwise retain the original field.

This changes color only: positions, covariance, opacity and Gaussian count stay unchanged. Gains are bounded to 0.5–2.0. The stage took 5.33–5.43 seconds per refined field across the three comparison clips. These are conditioning-photo diagnostics, not held-out scores.

### 5. Compose one persistent street

Standard keeps the local field's distant surfaces. For a moving route, use nearest 3D trajectory arclength with endpoint tangent extrapolation. Transition linearly from route to local opacity over the interval from **12 m before the local anchor to 6 m before it**. There is no later forward cutoff or lateral fade. Routes shorter than 24 m use the entire local field.

This is a fixed spatial operation. It does not change with the camera or playback time. Gaussian positions, colors, covariances and rotations are retained; opacity weights blend the fields, and zero-weight rows are removed. This handover is a coverage heuristic, not a measured confidence guarantee.

Standard has **one local neighborhood**. [Ultra](../ultra/README.md) adds a distance-selected neighborhood with its own fixed handover.

### 6. Add moving traffic and publish

In parallel with street generation, detect and associate real traffic observations and fit complete reusable meshes to supported silhouettes, dimensions, heading and trajectories. Preserve a stopped interval when the evidence supports it, and reject unsupported extrapolation. The Tesla follows its telemetry-derived motion. Asset Harvester is not required. Complete class meshes supply unseen surfaces; their trajectories come from the uploaded footage.

Publish the initial persistent world with traffic before movie encoding. In hybrid mode, publish the refined final world separately when ready. Save a deterministic chase movie, self-contained Three.js/Spark replay, stage timings and hashes. Successful processing means ready for review, not automatically approved visual quality. People, unsupported objects and some parked vehicles remain outside the automatic actor path.

## Reproduce through the application

From the repository root:

```sh
data/tools/rig-pipeline-web-venv/bin/python rig-pipeline/start.py
```

Use the [pipeline API](../../README.md#api) with **`recipe=standard`**, or select Standard in the upload app. New requests without a recipe default to [Ultra](../ultra/README.md). Existing accepted jobs retain their recipe.

Code responsibilities:

- [Recipe identity](../../rig_pipeline/recipes.py), [branch orchestration](../../rig_pipeline/providers/hybrid.py).
- [Cleanup and route generation](../../rig_pipeline/providers/atlas.py), [local camera bank and refinement](../../rig_pipeline/providers/local.py).
- [Shared exposure](../../rig_pipeline/providers/appearance.py), [fixed spatial composition](../../rig_pipeline/providers/blend.py).
- [Traffic fitting](../../rig_pipeline/processing/traffic.py), [publication](../../rig_pipeline/processing/worker.py).

Generated media and provider receipts belong under ignored `data/`, not in this recipe directory. Original inputs and previously published worlds are immutable.

## Measured quality and timing

| Historical Standard-equivalent run | Interactive draft | Completed result and movie |
| --- | ---: | ---: |
| `fast` | 216.497 s | 257.451 s |
| `hybrid` | 486.360 s | 1,583.739 s |

These runs selected the same single-local-field construction but predate the
explicit current recipe selection. The refined run includes a credit refusal and
funding pause; local refinement took 1,118.315 s including hosted wait and
download. The draft-only result does not establish five-minute refined quality.
The route-skipping optimization described above has no fresh-upload timing yet.

The inspected night route remains soft and streaky in places, and the turning
clip retains late-road fragmentation. Pause, orbit and translate when reviewing
the result; source-camera appearance alone is insufficient. See
[quality results](../../QUALITY.md) for timing scope, provider bottlenecks and the
matched Standard/Ultra findings.
