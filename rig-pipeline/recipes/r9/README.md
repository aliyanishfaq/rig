# Standard

R9 is the working baseline: **World Labs Chisel local completion, hosted splat refinement, one source-derived exposure correction, and a fixed spatial handover from the route draft**. Moving vehicles are separate complete assets on recorded or fitted trajectories. The street stays fixed when playback is paused; a new camera renders that same 3D world.

This recipe was selected for its overall quality across the night route, turning clip and stationary daylight event. It still fails in some views. In particular, early parts of the long night route remain soft and streaky, and the fresh turning clip has broken road geometry near 23–24 seconds. R9 is a reproducible baseline, not a declaration that those defects are solved.

## Identity and scope

| Item | Accepted value |
| --- | --- |
| Comparison name | Standard |
| API recipe | `standard` |
| Street recipe | `chisel-exposure-handover-v4` |
| Application recipe | `tesla-atlas-traffic-v6` (historical R9 runs used v4) |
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

R9 keeps the local field's distant surfaces. For a moving route, use nearest 3D trajectory arclength with endpoint tangent extrapolation. Transition linearly from route to local opacity over the interval from **12 m before the local anchor to 6 m before it**. There is no later forward cutoff or lateral fade. Routes shorter than 24 m use the entire local field.

This is a fixed spatial operation. It does not change with the camera or playback time. Gaussian positions, colors, covariances and rotations are retained; opacity weights blend the fields, and zero-weight rows are removed. This handover is a coverage heuristic, not a measured confidence guarantee.

This pinned R9 recipe has **one local neighborhood**. The separate `chisel-neighborhoods-v4` experiment adds a beginning neighborhood on longer routes. That improved some early views but caused severe occlusions in other moving and paused views, so it is not R9's default.

### 6. Add moving traffic and publish

In parallel with street generation, detect and associate real traffic observations and fit complete reusable meshes to supported silhouettes, dimensions, heading and trajectories. Preserve a stopped interval when the evidence supports it, and reject unsupported extrapolation. The Tesla follows its telemetry-derived motion. Asset Harvester is optional for better object appearance; it is not required and would not replace motion estimation.

Publish the initial persistent world with traffic before movie encoding. In hybrid mode, publish the refined final world separately when ready. Save a deterministic chase movie, self-contained Three.js/Spark replay, stage timings and hashes. Successful processing means ready for review, not automatically approved visual quality. People, unsupported objects and some parked vehicles remain outside the automatic actor path.

## Reproduce through the application

From the repository root:

```sh
data/tools/rig-pipeline-web-venv/bin/python rig-pipeline/start.py
```

Use the [pipeline API](../../README.md#api) with **`recipe=standard`** to pin this original baseline. Select Standard in the upload app to use this baseline. New requests without a recipe default to [Ultra](../r9-refined/README.md). Only `standard` and `ultra` are accepted for new jobs; the single-neighborhood RGBD experiment is retired. Existing accepted jobs retain their recipe.

Code responsibilities:

- [Recipe identity](../../rig_pipeline/recipes.py), [branch orchestration](../../rig_pipeline/providers/hybrid.py).
- [Cleanup and route generation](../../rig_pipeline/providers/atlas.py), [local camera bank and refinement](../../rig_pipeline/providers/local.py).
- [Shared exposure](../../rig_pipeline/providers/appearance.py), [fixed spatial composition](../../rig_pipeline/providers/blend.py).
- [Traffic fitting](../../rig_pipeline/processing/traffic.py), [publication](../../rig_pipeline/processing/worker.py).

Generated media and provider receipts belong under ignored `data/`, not in this recipe directory. Original inputs and previously published worlds are immutable.

## Evidence and timing

The frozen comparison lives under `data/rig-pipeline-quality/benchmarks/`: `anchor-0124` (long night route), `turn-0106` (turn from the same familiar night recording session), and `daylight-0556` (stationary daylight). Each `refined-exposure-handover/street.ply` is its R9 field; `comparison-gallery-final.json` records the shared actors and variants. The gallery publication is `data/rig-pipeline-quality/review-final-001/`, normally served at <http://127.0.0.1:8786/>.

| Run | Interactive world | Verified video/result | Interpretation |
| --- | ---: | ---: | --- |
| Fresh fast six-file HTTP upload | 216.497 s | 257.451 s | Uninterrupted draft run; late geometry still fails. |
| Resumed fresh hybrid upload | 486.360 s | 1,583.739 s | Includes credit refusal and funding pause; local refinement alone took 1,118.315 s. |

Those two jobs used the optional-neighborhood flag but this short route selected the same single-local-field branch. They are not a new HTTP benchmark of the explicit R9 flag. Timings begin at API ingress, exclude the earlier browser-to-Streamlit upload, and include overlapping stages; do not sum individual stages. A five-minute refined-quality result has not been demonstrated. See [quality results](../../research/README.md) and the [historical recipe comparison](../../research/README.md).

### Stage breakdown and bottlenecks

Measurements recorded November 25, 2026, on the familiar six-camera turning clip (24 seconds, source offset 4 seconds). These are observed wall-clock times, not SLAs or pure GPU times. Full-job clocks start at API ingress and exclude the browser-to-Streamlit upload hop. Stage clocks overlap; do not add their rows. “Before acceptance” includes local/shared admission gating and submission/retry overhead. “Accepted through download” can include provider queueing, execution, polling and downloads; these receipts do not separate those costs.

For context, the historical Standard-equivalent hybrid total above is **26 min 24 s**, with **18 min 38 s** in local refinement. It includes a credit failure and funding pause. The **4 min 17 s** fast total is draft-only and must not be used as Standard's refined latency.

The detailed table below is the **Standard branch inside the fresh Ultra job**, not a separate standalone Standard benchmark. It uses the original temporal R9 construction but shares admission and resources with Ultra's extra branch.

| Hosted stage | Before acceptance | Accepted through download | Total stage |
| --- | ---: | ---: | ---: |
| Empty-street cleanup | 474.70 s | 86.06 s | 560.76 s |
| Route generation | 0.53 s | 68.71 s | 69.24 s |
| Route draft splats | 19.81 s | 43.58 s | 63.38 s |
| Local Chisel views | 1.83 s | 50.63 s | 52.46 s |
| Local draft splats | 0.57 s | 48.68 s | 49.25 s |
| Local refined splats | 2.32 s | 1,322.31 s | 1,324.64 s |

**Bottlenecks:** hosted local refinement dominates (1,322.31 s after acceptance). Cleanup's 474.70 s pre-acceptance delay also held up every downstream street branch. Route generation and local Chisel view generation overlapped; draft lifting was much shorter than refinement. The refined exposure correction took 5.39 s and the Standard spatial blend 0.93 s, so these were minor costs in this run. Traffic fitting overlapped street generation and was already finished before cleanup completed.

Prioritize measuring and reducing shared admission contention and hosted refinement latency. Keep draft publication independent of final refinement; optimizing a one-second blend cannot recover the observed minutes. Do not infer standalone Standard's total by subtracting Ultra's extra stages.

Evidence: `data/rig-pipeline-quality/r9-refined-integration-001/completed-job.json` and `data/rig-pipeline/jobs/e8edbb66b55a48acbc09716bd46c2ad2/r9-base/**/timing.json`. Historical full-run qualifications are recorded in [quality results](../../research/README.md#measured-latency). The job predates the public Standard/Ultra naming; its stored names are unchanged.

## Noise reduction work

See [noise-reduction experiments](../../research/README.md) for trial decisions, the coverage hypothesis and comparison contract.

The current comparison is `data/rig-pipeline-quality/r9-noise-001/`. Freeze R9 and compare candidate fields and renderer settings on identical camera paths, lighting and actor tracks. Include 0/4/12/20/23/24 seconds, paused reverse and elevated orbits, translation, moving orbit, and the unaffected daylight control.

Covariance/outlier cleanup, local tangent-plane regularization and textured mesh extraction did not repair the street. MSAA provides modest vehicle-edge polish and is enabled for new interactive publications. The strongest inspected improvement on the turning clip combines the existing R9 beginning with a Chisel neighborhood centered halfway along travelled distance and refined in 3D. It reduces late road fragmentation, but still distorts markings and distant structures. That two-neighborhood comparison reuses a prior R9 field; it is not a fresh latency benchmark. The user subsequently selected its later-handover composition as the new upload default; see the [composite recipe](../r9-refined/README.md). The optional API's single-neighborhood spatial RGBD test is a separate comparison.

A per-frame blur or diffusion movie cannot establish an improved freely explorable 3D world.

Record source/output hashes, parameters, changed geometry, construction time and render time separately. Check after renderer sorting has settled. Preserve both the original and candidate. Promote only a useful improvement that survives motion and paused orbit without erasing lane markings, facades or vehicle contact. The earlier flat-road replacement was rejected because its raised seam and mismatched texture outweighed a smoother strip.
