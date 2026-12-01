# Ultra

The selected upload recipe keeps the complete [working R9 street](../r9/README.md), adds a Chisel neighborhood centered halfway along travelled distance, and blends into it later. The user selected this composition after inspecting the turning-clip comparison. It improves the inspected late road and vehicle visibility; distorted structures, weak tire contact and obstructed orbit angles still exist. It has not yet established quality on unfamiliar drives.

## Identity

| Setting | Value |
| --- | --- |
| API recipe | `ultra` (new-upload default) |
| Stored street recipe | `chisel-r9-distance-refined-v6` |
| Application version | `tesla-atlas-traffic-v6` |
| Quality | `hybrid` for both refinements; `fast` for drafts only |
| Original R9 comparison | Explicit `recipe=standard` |

Open [the local upload app](http://127.0.0.1:3000/), supply the six original camera videos, and choose **Ultra** and **Refined street**. The app submits this recipe explicitly. The [API reference](../../README.md#api) describes uploads, polling, previews and reviews. New streets and traffic tracks are derived from the uploaded files; the worker does not borrow a previous job's scene.

## Construction

1. Extract and rectify the synchronized footage once, preserving original presentation timestamps, camera identities, physical rig calibration and the common metric origin. Retain R9's temporal start/middle/end bank unchanged. Separately select each camera's actual exposure closest to half the travelled distance, retaining the same endpoint views. Save image, mask, pose and source-frame witnesses for both banks.
2. Mask traffic, the recording car and invalid pixels. Reuse masks and cleaned images only for identical witnessed exposures. Complete the temporal eighteen-view bank with Atlas Chisel; clean only the additional distinct distance exposures. Normally this adds six photographs. A stationary or identical bank explicitly reuses R9 without another neighborhood generation.
3. Build the full R9 branch: one temporal Chisel local generation, local draft and hosted refinement, shared source-derived exposure correction, and the original fixed handover. The Atlas Generate route draft is generated once when that handover uses it. New executions omit it only when the Standard base's exact `full_local_field` policy makes its contribution zero; older accepted executions keep their original behavior. This does not omit the distance neighborhood or change its later handover.
4. Generate the additional distance neighborhood with **Atlas Chisel** from its six real RGB views and calibrated poses. Generate the local camera bank, lift it to a draft, and refine it in parallel with the temporal neighborhood. Check coordinates and apply the same guarded source-exposure correction.
5. Blend the full R9 field into the distance field over the fixed interval **six metres before the distance anchor to the anchor itself**. The blend is spatial and persistent; it does not follow the viewer or change with playback. This later interval preserves the R9 street longer than the first comparison's handover.
6. Fit moving traffic separately from the same upload, place the Tesla on its telemetry-derived trajectory, and publish a persistent interactive replay plus a movie. The combined draft can be reviewed while refinement continues. Final success requires both requested refinements and verified output artifacts. Asset Harvester is not required.

Request identities and artifact hashes protect checkpoint reuse. Interrupted jobs require the matching processing implementation; upgrading source does not silently migrate their inputs. Existing completed worlds and their accepted recipes stay unchanged.

## Evidence and latency

The selection came from `data/rig-pipeline-quality/r9-noise-001/stop-go-chisel-late-handover/`. That experiment reused an already refined R9 field and added a new distance neighborhood. The extra Chisel generation took **34.13 s**, its hosted refinement **1,035.36 s**, and local composition about **1 s**. These are component timings, not a fresh-upload total. The [frozen comparison gallery](http://127.0.0.1:8788/) retains the paired moving orbit and paused inspections.

The previous **700.259 s** fresh upload was `r9_spatial` in fast mode, using one distance RGBD draft. It is a different recipe and does not measure this refined composition. The original R9 timings are also historical controls. The first fresh upload completed in 2071.552 s (34 min 32 s), with its draft interactive at 923.958 s. Shared admission and rate-limit waits are included; see [quality results](../../research/README.md#fresh-composite-upload-and-two-recipe-viewer).

Parallel refinements avoid adding their durations serially, but shared provider admission, downloads, preparation and publication still contribute to total latency. Five-minute refined quality has not been demonstrated. The stationary reuse case has a different cost profile from two distinct neighborhoods.

Fresh preparation checks used both the moving turn and stationary daylight originals. The turning run retained every original R9 image, mask, exposure and pose, with exactly 24 unique source masks across its two banks. The stationary run matched the original R9 images, masks, camera calibrations and ego trajectory exactly and selected reuse with 18 masks. These checks validate preparation and reuse; they do not measure novel-view image quality. Receipts are under `data/rig-pipeline-quality/r9-refined-integration-001/`.

The accepted handover is a coverage heuristic derived from one familiar turn. Preserve the original R9 variant for comparisons and evaluate other drives, paused orbits, turns and occlusion before claiming generalization.

### Measured timing breakdown and bottlenecks

Measurements recorded November 25, 2026, on the familiar six-camera turning clip (24 seconds, source offset 4 seconds). These are observed wall-clock times, not SLAs or pure GPU times. Full-job clocks start at API ingress and exclude the browser-to-Streamlit upload hop. Stage clocks overlap; do not add their rows. “Before acceptance” includes local/shared admission gating and submission/retry overhead. “Accepted through download” can include provider queueing, execution, polling and downloads; these receipts do not separate those costs.

| Fresh Ultra milestone | From API ingress |
| --- | ---: |
| Interactive combined draft | 923.958 s (15 min 24 s) |
| Verified draft movie | 971.811 s (16 min 12 s) |
| Completed refined replay and verified movie | 2,071.552 s (34 min 32 s) |

The original Standard branch's timings are documented [in its README](../r9/README.md#stage-breakdown-and-bottlenecks). The additional distance branch measured:

| Hosted stage | Before acceptance | Accepted through download | Total stage |
| --- | ---: | ---: | ---: |
| Empty-street cleanup | 0.34 s | 43.71 s | 44.05 s |
| Local Chisel views | 0.39 s | 45.63 s | 46.02 s |
| Local draft splats | 149.10 s | 64.04 s | 213.14 s |
| Local refined splats | 306.69 s | 966.60 s | 1,273.28 s |

| Shared/local stage | Measured duration |
| --- | ---: |
| Input preparation | 13.97 s |
| Source masks | 14.26 s |
| Traffic geometry | 1.27 s |
| Traffic asset fitting | 179.56 s |
| Draft publication | 0.42 s |
| Draft movie render | 47.81 s |
| Distance refined exposure correction | 5.54 s |
| Final publication | 1.00 s |
| Final movie render | 74.67 s |

**Bottlenecks and critical path:**

- The shared Standard cleanup waited **474.70 s** before acceptance, delaying both street branches. Its actual accepted-through-download interval was **86.06 s**. Investigate shared admission contention separately from model latency.
- Both local refinements ran concurrently. Standard took **1,322.31 s** after acceptance; distance took **966.60 s**, following **306.69 s** before acceptance. Standard's download finished about **8.25 s later**, making it the last hosted refinement to complete. Adding the two refinement durations would misstate end-to-end time.
- Distance draft lifting spent **149.10 s** before acceptance and **64.04 s** afterward; this delayed the combined interactive preview. Traffic fitting took **179.56 s** in parallel and had finished well before the street was ready.
- Final movie rendering added **74.67 s** after publication. Publication itself took **1.00 s**. Exposure correction and spatial blending are seconds-scale; hosted refinement and admission waits are the first optimization targets.

The earlier reuse experiment measured **34.13 s** for extra Chisel generation, **1,035.36 s** for distance refinement and approximately **1 s** for composition, but started with a finished Standard world. Keep it separate from this fresh-upload benchmark. Stationary inputs can reuse an identical anchor bank; no fresh full-run stationary Ultra latency is established here.

Evidence: `data/rig-pipeline-quality/r9-refined-integration-001/completion.json`, `completed-job.json` in that directory, and `data/rig-pipeline/jobs/e8edbb66b55a48acbc09716bd46c2ad2/{r9-base,distance}/**/timing.json`. The accepted historical alias is `r9_refined`; the current name is Ultra. Preserve the original receipts.

For future comparisons, record API ingress, interactive-preview readiness, final-world readiness and verified-video completion separately, plus each provider stage's start/acceptance/download timestamps. Record retries, credit pauses, shared-gate waits, reused inputs and overlapping branches. Compare the same clip and quality mode before claiming a speedup.

## Fresh-run judgment

The fresh comparison does not show a clear overall composite win: R9 has cleaner late-road markings, while the additional field supplies coverage and detail but also distorted tiles and dark streaks. Both outputs remain selectable. The ordinary menu shows **Standard** and **Ultra**, with refinement status separately. The original R9 already includes hosted refinement; the API name `ultra` identifies the two-neighborhood composition, not a refinement stage missing from R9.
