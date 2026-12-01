# Research record

Historical findings only. The application runs R9 Standard and R9 Ultra.
Retired jobs remain readable but cannot be resumed by this package.

---

## BENCHMARK.md

# Historical v2 six-camera pipeline benchmark

**Scope:** This record is for the earlier draft-only, Tesla-only v2 recipe. It does not measure the newer hybrid street and traffic pipeline.

One fresh, uninterrupted run completed in **297.99 seconds (4 min 58 s)** on November 25, 2026. This establishes one local result within five minutes; it is not a latency guarantee or evidence of production visual quality.

The run used `tesla-atlas-ego-v2`, job `d044d9be25234e5ea11ee58cb004432e`, with six original MP4s from session 009, segment 0124. It processed 24 seconds starting at 4 seconds, in one worker attempt. All six uploaded hashes match the original inventory. No prior scene, mask or trajectory outputs were reused. Shared physical camera calibration, model weights and the licensed Tesla mesh were already installed. This recording session was previously inspected; it is not a blind generalization test.

## Measured latency

The clock starts at API request ingress and ends when all published artifacts, including timings, are ready. It includes the local API upload, queue, cloud service waits/downloads, and rendering. It excludes the initial browser-to-Streamlit file transfer, dependency installation and earlier development. This was a configured, warm local Mac with an Apple M5 Pro renderer.

| Stage | Seconds |
| --- | ---: |
| API upload, queue, input verification | 0.69 |
| Calibrated frames and ego trajectory | 12.29 |
| Static masks | 8.67 |
| Upload conditioning images and masks | 51.56 |
| Atlas empty-street completion | 56.62 |
| Atlas novel views | 74.82 |
| Atlas draft 3D lifting | 49.93 |
| Coordinate checks and publication | 1.27 |
| Video render, encode and output verification | 40.78 |
| Other orchestration | 1.37 |
| **Total wall time** | **297.99** |

Provider receipts separately measured 56.61 seconds for cleanup, 74.81 for novel-view generation and 49.92 for lifting, including downloads. Each task was submitted exactly once, with three new operation IDs distinct from the development runs. Pure frame capture took 36.92 seconds within the 40.74-second rendering stage. Small differences between receipt clocks and stage clocks are orchestration overhead, not additional model runs.

## Output and checks

The result is a persistent field of **524,288 Gaussians**, conditioned by 15 usable cleanup views and then 10 RGBD references with 32 novel target cameras. The same completed Tesla mesh follows 193 telemetry-derived samples over 24 seconds and 91.01 metres. The published samples and calibration hashes match this job's prepared trajectory.

The H.264 video is **1280 × 720, 24 fps, 577 frames, 24.041667 seconds**; the extra endpoint frame represents source time 24.0 seconds. Three HTTP range requests returned 206 with bytes matching the local video. Published field and video hashes match their generation/render receipts. The video renders the persistent 3D assets directly.

The replay serves vehicle attribution. Raw uploads, provider responses and non-public processing receipts were blocked, including encoded parent-path traversal. The public replay has no symlinks or private credential/path markers in its JSON. API and local timing records agree. **Review remains pending**: successful generation did not approve the result.

Preview inspection found a continuous road and a clear Tesla, with a street that remains soft and distorted compared with the earlier manually assembled hybrid. Prompt-enhanced cleanup removed nearby invented cars in the inspected output; distant residual traffic may remain. Surrounding traffic is not reconstructed as moving actors in this pilot. The Tesla is a licensed appearance proxy, and wide-view completion quality still needs human review. This run supports the six-camera layout of this particular physical car.

## Development runs, excluded from the benchmark

| Run | Outcome |
| --- | --- |
| `f1a9925bf4e84400b1d89a102731bb8a` | Failed after 21.43 seconds because a cropped context retained too little street evidence. No generation operation was accepted. |
| `dc917d7526a146a5846868e102dfa64d` | Completed in 422.57 seconds across two attempts, including a development pause to fix depth-confidence asset serialization. The saved cleanup operation was reused; there were three generation submissions total. This is not a clean latency measurement. |

A later subprocess cleanup fix changes the failure path after a numerical worker exits nonzero. It does not change this recorded result; its final source receipt is separate from the measured run.

Private local evidence: [benchmark audit](../data/rig-pipeline/benchmark-audit.json), [input audit](../data/rig-pipeline/benchmark-input-audit.json), [job timings](../data/rig-pipeline/jobs/d044d9be25234e5ea11ee58cb004432e/artifacts/timings.json), [render receipt](../data/rig-pipeline/jobs/d044d9be25234e5ea11ee58cb004432e/artifacts/render.json), [development audit](../data/rig-pipeline/integration-resumed-job-audit.json), [final processing source](../data/rig-pipeline-audit/processing-final-source.json). These ignored artifacts are available on the configured Mac, not in a fresh clone.


---

## QUALITY-V3.md

# Restored street completion and moving traffic

The v3 local pilot restores the earlier Combined Street method family: a route-wide Atlas draft, a compact Atlas local field, and a persistent spatial blend. The default mode refines the local field while publishing a draft replay first. Traffic detection and fitting overlap world generation. Vehicles use complete reusable meshes; Asset Harvester is optional appearance work, not a motion dependency.

## Fresh six-file integration

Job `359f8439a0c341f1a0b8f7a9361dd3f5` was submitted through FastAPI using six original MP4 streams, 24 seconds starting at four seconds. No prepared images, trajectories or generated worlds were copied into this job. This is familiar segment 0124, not a blind generalization test.

The initial playable video and replay were verified in **309.845 seconds (5 minutes 9.845 seconds)** from API ingress. It contains the Tesla plus six accepted traffic track segments. Segments do not equal distinct vehicles: identity joins across gaps/cameras remain incomplete. The red sedan and partly observed articulated truck were rejected rather than assigned unsupported trajectories.

| Measured stage | Seconds | Interpretation |
| --- | ---: | --- |
| Atlas input uploads | 13.868 | Four uploads overlap; the earlier sequential implementation took 51.56 seconds on this footage |
| Static cleanup | 61.667 | Shared by route and local branches |
| Route RGBD generation | 115.972 | Runs concurrently with local generation; provider variability matters |
| Local RGBD generation | 45.875 | Eighteen local targets |
| Local draft lifting | 39.295 | Shares exactly the local RGBD bank used for refinement |
| Route draft lifting | 44.193 | One persistent route field |
| Traffic detection and fitting | 116.734 | Internal processing time, overlapping provider work |
| Preview publication and video rendering | 46.697 | Includes 577 frames at 1280×720, 24 fps |

These stage times overlap and must not be added to obtain total latency. Setup and prefetching model weights are excluded. Browser-to-Streamlit upload is excluded; Streamlit-to-API upload is included.

After the initial replay was published, a transient `fetch failed` error interrupted a read-only status poll for local refinement. The same saved cloud operation was resumed. The initial replay and its timing were preserved. Final elapsed time therefore includes interruption and recovery; it must not be reported as an uninterrupted benchmark. The final replay completed in **1,215.195 seconds (20 minutes 15.195 seconds)**, including that interruption and recovery. Final capture produced577 frames in69.096 seconds. `data/rig-pipeline/v3-final-audit.json` verifies the unchanged preview, identical actor/camera program across initial/final videos, six single-submission provider operations, artifact containment and pending review.

## Controlled street comparison

The separate `data/rig-pipeline-quality/local-001/` experiment reused the earlier route and cleanup inputs to isolate the local field. Its local draft and local refinement use the same eighteen generated RGBD frames, fixed blend weights, actor asset, and fourteen matched camera/time samples. It is an incremental ablation, not another fresh upload benchmark.

Local refinement, including download and one status-poll recovery, took 1,058.767 seconds. In the matched central orbit, the refined result has clearer road markings, fences and facade edges than the draft. Earlier and later route sections remain soft, and blend seams and warped geometry remain visible. One local anchor does not improve the whole route. The evidence is saved in `inspection-refined/chase-comparison.jpg` and `inspection-refined/orbit-comparison.jpg` under that private experiment directory.

## What is still open

The vehicle library provides closed roofs and consistent geometry quickly, but a generic body class is not the photographed vehicle's exact identity. Paint under night lighting, clipped views, articulated trucks, cross-camera association, parked vehicles and pedestrians need further work. An image-to-3D hero asset can be tested independently with the same frozen motion.

The current replay verifies engineering behavior, including moving actors, pause/scrub/orbit, persistent world selection, and video playback during status polling. It has not been approved as matching the user's preferred visual quality. Cross-clip experiments retain source hashes, fixed cameras, model request identities, cache status, stage timings and failures; no reused world is counted as fresh generation.

## Post-benchmark fixes

After preserving the complete timed run, the ordinary pipeline received an sRGB-to-linear paint correction, lamp-material correction, and bounded retries of read-only polls for the same accepted Atlas operation. The retry recovery was exercised with one injected transport error followed by a real successful GET, with zero task submissions. Orbit/pan/travel now keep the camera above a conservative ego-ground floor; calibrated cameras remain unchanged. A separate appearance-only replay verifies these changes without rewriting the measured job.

The completed Streamlit flow was checked in the browser: initial/final selection changes the video and world links, approval is unavailable while viewing the initial result, and the refined video has the expected24.041667-second encoded duration. The final world contains moving traffic; source-camera mode hides the ego mesh. In the corrected viewer, the formerly underground orbit drag changes only the camera, leaves world/actors/time fixed, and stays above the road.


---

## QUALITY_RESULTS.md

# Quality and latency results

## Working recipe

**[R9 plus a refined distance neighborhood](recipes/r9-refined/README.md)** is the selected upload default. The user selected the later-handover composition after the turning-clip comparison below. The [original R9](recipes/r9/README.md) remains unchanged as a pinned control; its earlier cross-clip evidence does not establish generalization of the new addition.

The strongest general recipe in this comparison is a World Labs Chisel local street, hosted refinement, one shared source-derived exposure correction, and a fixed route handover that retains distant local geometry. Cutting the local field off with the earlier bounded blend removed useful facades and road surfaces. Changing that composition recovered much of the previously preferred combined-street appearance.

The default is `chisel-r9-distance-refined-v6` (`r9_refined`): full R9 plus a distance-selected Chisel neighborhood and later handover. `recipe=r9` preserves `chisel-exposure-handover-v4`. Saved jobs keep their accepted recipe.

The application publishes a verified initial street with moving traffic before encoding its movie. Hybrid processing then replaces the local draft with its refined field. Both are persistent 3D representations: time moves the same vehicle assets along fitted tracks, and orbiting renders the static field directly. Completing a pipeline is separate from approving its visual quality.

## Measured latency

| Run | Interactive replay | Verified result | Interpretation |
| --- | ---: | ---: | --- |
| Fresh fast upload | 216.497 s | 257.451 s | Six original files through HTTP, one uninterrupted attempt, fresh scene and traffic outputs. Draft quality: soft early geometry and severe late stretching remain. |
| Resumed hybrid upload | 486.360 s | 1,583.739 s | Includes the first 41.514 s credit-admission failure and funding pause. About 202.9 s from resume to interaction; preparation from the first attempt was reused. This is not an uninterrupted benchmark. |

The hybrid refinement stage alone took 1,118.315 s, including its hosted wait and download. Final processing succeeded with review still pending. The fresh hybrid has a substantially cleaner start. Road fragmentation persists in the settled 24-second chase. The immediate 12-second side view showed transient colored fragments after scrubbing, but they cleared in the later settled capture; its static road is coherent, with approximate median and vehicle-ground alignment.

These clocks begin at server ingress and exclude the browser-to-Streamlit upload hop. The fast run completed within five minutes on one repeated turning clip; it does not establish a five-minute refined-quality SLA. Its accepted recipe enabled the optional-neighborhood machinery, but this short drive did not qualify for another anchor. The final explicit source-exposure handover default follows the same effective branch; branch-equivalence tests are not a new HTTP benchmark of that recipe flag.

## What was compared

Six core families were route draft, local draft, combined drafts, local hosted refinement, multiple local anchors, and bounded local CUDA refitting. Additional controls changed RGBD conditioning, source exposure, coverage policy, requested draft capacity and the number of refined neighborhoods.

- **Refinement plus source exposure and handover** produced the most dependable improvement across the three clips. The production exposure stage took 5.33–5.43 s per field, including source rendering, fitting and color application. Geometry and opacity remain unchanged.
- **RGBD local generation** preserved daylight appearance better, but on the turn it retained a generated black-car remnant from cleanup. Refinement did not remove that static obstruction. It is retained as a comparison, not the general default.
- **Additional refined neighborhoods** greatly improved the beginning of the night drive. The original handover introduced severe colored obstructions during the moving orbit; balanced support improved motion but both variants could completely obscure the Tesla at a paused reverse angle. They remain optional experiments. The additional start refinement took about 17 min 15 s from acceptance through download, using cached inputs; parallel production latency was not measured.
- **Local CUDA refits** at 60–300 s did not replace hosted refinement quality. All three 300 s local controls retained or increased mottling and colored fragments. The RGB-mask diagnostic did not rescue the result. Cold setup and export are separate from optimizer time.
- **Requested larger fast drafts** still returned 524,288 Gaussians on all three trials. They do not demonstrate a fast 2M alternative.

A separate source-supported planar road repair used 294 existing photographs and masks, taking **6.74 s** for mask preparation and field construction (plus 10.99 s for 56 comparison renders). It smoothed a narrow strip but introduced a conspicuous raised seam and mismatched patch at 24 seconds, while surrounding confetti remained. The trial was rejected and did not change the application or gallery. [Road-repair results](../data/rig-pipeline-quality/road-repair-001/RESULTS.md).

## R9 noise and source-anchor follow-up

The [R9 noise log](recipes/r9/NOISE-EXPERIMENTS.md) records covariance cleanup, surface regularization, renderer controls, free-space tests, textured meshes and new local anchors. Simple smoothing and meshing did not resolve the geometric failure. MSAA improves vehicle edges; it is enabled in newly published interactive replays.

On the 28.061 m turning clip, the temporal midpoint has travelled only 0.0028 m. Actual half-distance exposures occur around 21.7 s. Selecting those real photographs produces a more continuous late-turn road. A Chisel local refinement took 1,035.36 s, and the RGBD counterpart took 1,008.70 s. Chisel is the stronger late-road candidate; RGBD refinement obscures the Tesla from two final-time orbit angles. Combining the existing R9 beginning with the new Chisel field improves the late road, but its first handover still partly buries the car near 20 s during moving orbit. Those artifacts are not hidden by a successful still image or test suite.

Moving the fixed handover later, from anchor minus 6 m to the anchor itself, restores visibility at the inspected 20 s failure without losing the improved late road. This requires only reweighting the existing fields, not another generation call. The candidate and exact comparison poses are retained in `stop-go-chisel-late-handover/` inside the noise run; The user subsequently selected this composition as the upload default. Other-drive validation remains outstanding.

The final [noise comparison gallery](http://127.0.0.1:8788/) includes matched moving-orbit movies, paused orbits and the separate fresh API result. Its immutable publication is `data/rig-pipeline-quality/r9-noise-001/review-refined/`. Playback and interactive inspection passed; another close orbit angle still exposes an obstruction inherited from R9, so this is a localized quality improvement, not complete free-camera robustness.

The optional upload API now accepts `recipe=r9_spatial` (`rgbd-distance-handover-v5`), preserving actual per-camera exposures, source witnesses, endpoints, exposure correction and fixed spatial composition. That alias remains a separate comparison. A fresh six-file `quality=fast` HTTP job **d9378612242146cc9b8894488b07d068** succeeded in **700.259 s (11 min 40 s)** with the Tesla and three newly fitted traffic tracks. No prior scene, mask or traffic fit was reused. The result improves late road continuity, while gray fragments, distorted structures and imperfect grounding remain. Browser checks verified playback, pause, scrub and orbit; review remains pending.

That fresh run spent 145.677 s before the cleanup's first HTTP attempt and approximately 235.7–238.6 s before the two concurrent generation submissions. These are waits in the shared Atlas admission mechanism, included in the end-to-end result; they are not model execution times. No admission refusal occurred in this job's own recorded attempts. The total cannot be treated as isolated model latency, and subtracting waits does not establish a five-minute SLA. Receipts: `data/rig-pipeline-quality/r9-noise-001/spatial-integration/fresh-fast-summary.json` and `fresh-fast-result.json`.

The fresh single-neighborhood API run is distinct from the two-neighborhood comparison assembled with an already refined R9 beginning. The latter demonstrates a quality hypothesis, not the cost or latency of generating both neighborhoods from a new upload. This follow-up uses a familiar turn; it does not establish cross-drive generalization.

## Fresh composite upload and two-recipe viewer

A fresh six-file `r9_refined`, `quality=hybrid` upload completed in **2071.552 s (34 min 32 s)**. The combined draft became interactive at **923.958 s** and its video was verified at **971.811 s**. This included substantial shared Atlas admission and rate-limit delays. R9 cleanup waited 474.70 s before acceptance; the distance refinement waited 306.69 s. Accepted-through-download refinement durations were 1,322.31 s for the temporal R9 local field and 966.60 s for the distance field. Branches overlap, so these values must not be added or treated as pure GPU execution time. The R9 branch inside this combined job is not an independent standalone latency benchmark.

The fresh visual comparison is mixed. Original R9 is already much cleaner than the earlier particle-heavy field and has a cleaner late road in the inspected chase views. The added distance field supplies more intersection detail and removes an occluder in one elevated view, but introduces repeated or stretched crosswalk tiles, dark road streaks and a cooler junction patch. All six inspected 20-second orbit headings retain Tesla visibility. Both fields still have distorted distant geometry and weak tire contact. This fresh run does not establish the composite as consistently better. The selected default remains available alongside its unchanged R9 comparison.

The viewer now exposes exactly **R9** and **R9 + distance completion** for this composite recipe. A separate **Draft preview** or **Refined** label describes quality stage. Intermediate fields and duplicate selected-field entries remain in engineering data, outside the ordinary menu. Both preview and final frontend revisions preserve all model, trajectory and movie bytes.

Live job: `e8edbb66b55a48acbc09716bd46c2ad2`. Reproducibility, provider timings, source hashes, stationary reuse proof, matched contact renders and presentation revision receipts are under `data/rig-pipeline-quality/r9-refined-integration-001/`. The fresh inputs are the familiar turning clip, not a blind evaluation; review remains pending.

## Traffic, scope and limitations

Asset Harvester is not required. The normal worker fits reusable complete vehicle meshes to observed silhouettes, dimensions, heading and bounded trajectories. A source-driven fallback restores a prominent side-clipped lead car, including its stopped interval before motion. It preserves prior accepted tracks and rejects unsupported extrapolation. Mesh appearance is approximate; a higher-fidelity object generator could improve appearance, but would not replace detection, association or tracking.

E64 corrects a stop/restart heading defect reported in the daytime 0188 replay. Low-speed position noise had entered angle unwrapping before unsupported directions were replaced, producing a full artificial rotation during restart. New normal traffic fits unwrap only supported directions and hold the last reliable heading through a stop, retaining the existing speed threshold and smoothing. The matched 24-second chase and moving-orbit renders change only lead-car yaw; street, asset bytes, positions, timestamps and other actors are unchanged. The source footage and renders confirm removal of the spin; two other recorded moving turns retain their original headings exactly. Source box overlap improves during the bad interval, while the whole-track median changes from .7851 to .7823. This is a specific motion correction, not a street-quality or traffic-coverage improvement. Original E62 outputs remain frozen, R9 Ultra remains the upload default, and interactive review of the new pairs is recorded separately. Evidence: `data/r9-experiments/campaign-001/runs/E64/traffic-heading-001/` and [E64 notes](../reconstruction/R9%20experiments/E64/README.md).

The comparison covers a familiar night route, a new turn from the same familiar recording session, and a new stationary daylight event. All use the same physical six-camera Tesla calibration. It is not evidence of arbitrary dashcam or single-camera support. Main street comparisons use identical frozen actor banks, lighting and camera programs; restored traffic is a separate replay. Parked-vehicle restoration remains incomplete. Road alignment, tire contact, seams, floaters and occlusion can still fail in novel views. No recipe won every pose.

Reserved source exposures stayed out of generation and fitting. Source-exposure metrics use conditioning images and are not held-out quality scores. The CUDA instance and temporary keys were removed after verified output transfer; the compute estimate was $4.92, including boot and shutdown lag, not an invoice.

## Reopen the comparison

The local gallery is at http://127.0.0.1:8786/. Its final publication is `data/rig-pipeline-quality/review-final-001/`; detailed experiment records remain under `data/rig-pipeline-quality/benchmarks/`. Private source footage and provider records are not copied into the public gallery.

```sh
PYTHONPATH=reconstruction data/tools/rig-pipeline-web-venv/bin/python \
  -m generative_street.review_server \
  --directory data/rig-pipeline-quality/review-final-001 --port 8786
```

Use the range-capable review server for browser movie seeking. The upload application remains on http://127.0.0.1:8501/.


---

## RECIPE-COMPARISON.md

> Historical experiment record. New jobs support only [R9 Standard and R9 Ultra](recipes/README.md).

# Earlier combined street versus the initial v2 FastAPI recipe

## Current working recipe

Use **[R9 plus a refined distance neighborhood](recipes/r9-refined/README.md)** for the selected upload recipe today. It retains the full original R9 street and adds the preferred distance-based Chisel field with later handover. `recipe=r9` retains the original baseline. The rest of this document preserves the historical v2 diagnosis; its references to the current pilot refer to v2 at the time of that comparison.

Verified against saved requests, receipts and v2 source on November 25, 2026. This is the diagnosis that motivated v3; it is retained as a historical comparison. The current implementation is described in README.md.

The combined street at <http://127.0.0.1:8784/?world=atlas-hybrid> is **a manually selected blend of two World Labs Atlas reconstructions, with five separately animated vehicle assets**. The current FastAPI pipeline uses **one Atlas draft reconstruction and only the recording Tesla**. It is not an automated reproduction of that combined street.

I simplified the pipeline to pursue the five-minute timing target, omitting the local quality refinement, spatial combination and surrounding-traffic reconstruction. That changed the accepted recipe and traded away the quality and traffic you wanted. The measured 4 min 58 s result therefore does not establish that the earlier result can be produced in five minutes.

This document records what actually ran. It does not change the implementation or launch generation.

## 1. Side-by-side

| Component | Earlier combined street | Current FastAPI pilot |
| --- | --- | --- |
| World provider | World Labs Atlas | World Labs Atlas |
| Empty-street cleanup | Atlas Chisel, 18 posed images, manually expanded and inspected masks | Atlas Chisel, automatic masks; 15 accepted images in the benchmark |
| Route generation | Atlas Generate, 10 RGBD contexts, 32 target cameras | Atlas Generate, 10 RGBD contexts, 32 trajectory-derived targets |
| Route lifting | Draft, 524,288 Gaussians | Draft, 524,288 Gaussians |
| Additional local world | Chisel: six midpoint contexts → 18 local views → refined 2,000,000-Gaussian world | Absent |
| Final street | Spatial alpha blend: 2,054,184 retained Gaussians | Single draft field; no combination |
| Moving actors | Tesla, SUV, dark sedan, red sedan, semi | Tesla only |
| Traffic completion | Three Asset Harvester cars; procedural semi; track registration and manual inspection | Absent; traffic is masked out of street inputs |
| Tesla | Licensed Model 3 Highland mesh on recorded telemetry | Same type of reusable licensed asset on this upload's telemetry |
| Quality selection | Multiple candidates and matching playback/orbit inspections; manually selected region boundary | Structural checks, render verification and pending human review; no automated equivalent selection |
| Exported chase video | 1920×1080, 24 fps | 1280×720, 24 fps |
| Timing | Local refinement alone: 986.01 s; no measured automatic end-to-end hybrid run | One uninterrupted warm run: 297.99 s, with the reduced recipe |

“Atlas” here identifies the hosted task/API family. The saved requests identify `atlasChisel`, `atlasGenerate` and `posedImages2Splats`; they do not establish a pinned downloadable checkpoint or an independently verified internal model version. This is not a switch to WorldMirror or WorldStereo.

## 2. Exact earlier combined-street recipe

### A. Prepare the six feeds and common coordinates

The selected example is session 009, segment 0124: 24 seconds, corresponding to source-video seconds 4–28, travelling about 91.011 metres. The six roles are front, back, left pillar, right pillar, left repeater and right repeater. Original files are the six `2026-11-23_19-53-00-{role}.mp4` recordings in the local Tesla archive.

Use this physical car's lens/mount calibration, original presentation timestamps and Tesla SEI speed/heading. Preserve actual exposure times rather than pretending all camera images occurred simultaneously. Rectify the views and express cameras, street and vehicles in one metric Rig frame: X forward, Y left, Z up; OpenCV axes inside each camera. Apply the common origin translation once.

Select six images at each nominal anchor 0, 12 and 24 seconds: 18 photographs. Actual exposure timestamps, crop intrinsics, poses and hashes are retained in the preparation manifests. The broader experiment also had 294 real training exposures and reserved images; those were not all supplied as Atlas contexts.

### B. Remove traffic from the static street

Use vehicle/person/bicycle segmentation and valid-image masks. The first cleanup generated replacement cars and was rejected. The accepted run, `atlas-cleanup-empty-road`, enlarged unknown regions with **97-pixel dilation at 1280×720**, plus component bounding rectangles expanded **55 pixels sideways, 35 above and 115 below** to cover wheels, shadows and reflections.

White mask pixels preserve the image; black pixels request completion. This was aggressive: the weakest accepted late right-pillar image retained approximately 3.75% known pixels. The masks and resulting empty-street images were inspected manually.

Submit **`atlasChisel`**, 18 posed masked target frames, 1280×720, **`returnDepth=true`, `enhancePrompt=true`, seed 42**. Use the resulting clean street RGB and depth downstream. The exact requested prompt is in Appendix A; prompt enhancement means it is not necessarily the final internal prompt. Accepted cleanup took **86.22 s**.

### C. Build the route-wide draft

From the accepted cleanup select **10 RGBD contexts**: all six midpoint roles, plus front/back at the start and end. Submit **`atlasGenerate`**, **32 target cameras**, 1280×720, **`returnDepth=true`, `enhancePrompt=false`, seed 42**.

The target bank was manually arranged along this route:

- At X = 0, 30, 60 and 90 m, Y = 0.008 × X, Z ≈ 0.639686 m: six headings, 0°, 60°, 120°, 180°, 240°, 300° at each station (24 cameras).
- At X = 15, 45, 75 and 105 m, the same Y rule and Z: headings 0° and 180° (eight cameras).
- These heights are in the centered Rig frame, about 1.6 m above its road plane. Full-precision camera matrices and intrinsics are in the linked preparation/request files, not recoverable merely from these rounded positions.

Generate took **78.35 s**. Lift the **32 generated posed RGBD frames** with **`posedImages2Splats`, `refine=false`, `enhancePrompt=false`** to produce **524,288 Gaussians**, taking **43.69 s**. Decode and validate the field into the same Rig coordinates.

The hybrid uses **`atlas-generate-route/draft/rig-gaussians.ply`**. The parent directory also contains a separate `refine=true` route experiment: that 2,000,000-Gaussian field took 1,017.51 s and had obstructed chase views. It was **not** the route component selected for the hybrid. Changing FastAPI to `refine=true` alone would not reproduce the successful result.

### D. Independently generate and refine the local midpoint world

Use the **six cleaned midpoint photographs** as contexts for a local **`atlasChisel`** request. This branch uses 18 generated views, not the route branch's 32 views.

Subtract the same midpoint optical-center centroid from every context/target position:

```text
[59.933390633090085, 0.6628420439602475, 5.551115123125783e-17] metres
```

Keep rotations, intrinsics and metric scale unchanged. Local target positions are `[-1,0,0.64]`, `[1,0,0.64]` and `[0,1.5,2.8]`, each with the six headings 0°, 60°, 120°, 180°, 240°, 300°. These positions are in the translated local frame. Exact orientations/intrinsics remain in the saved request.

Submit **18 target frames + six context frames**, 1280×720, **`returnDepth=true`, `enhancePrompt=false`, seed 42**. Centered local generation took **43.54 s**. Lift the **18 generated RGBD frames** with **`posedImages2Splats`, `refine=true`, `enhancePrompt=false`**. That produced **2,000,000 Gaussians in 986.01 s (16 min 26 s)**. Restore the centroid translation exactly once on export.

The selected file is **`atlas-midpoint-centered/rig-gaussians.ply`**. Centering alone was not demonstrated to fix the street: a matched absolute-coordinate local generation also worked. This local field looked substantially better through much of the middle/later route, but failed early and still had problematic viewpoints.

### E. Combine the two fields spatially

The exact selected construction is recorded in [the hybrid receipt](../data/reconstruction/generative-street-002/atlas-route-hybrid/receipt.json) and [construction script](../data/reconstruction/generative-street-002/atlas-route-hybrid/make_field.py).

For each Gaussian at world coordinate X:

```text
w_draft(X) = clip((53 - X) / 6, 0, 1)
w_local(X) = 1 - w_draft(X)
alpha_out = sigmoid(input_opacity_logit) * weight
output_opacity_logit = logit(alpha_out)
```

Discard zero-weight Gaussians. X ≤ 47 m uses only route draft; X ≥ 53 m uses only local quality; the intervening six metres blend their opacity. Preserve positions, SH0 appearance coefficients, scales and rotations. This is one persistent field, not a time-based background switch.

| Component | Original Gaussians | Retained |
| --- | ---: | ---: |
| Route draft | 524,288 | 326,223 |
| Local quality | 2,000,000 | 1,727,961 |
| **Combined** | | **2,054,184** |

Output: `atlas-route-hybrid/rig-gaussians.ply`.

SHA-256: `8cc6486f9ed8a11d5d71b23c543de964dcbfbb231bb8cac2bb4b6fa681ebaae7`.

**The 47–53 m boundary was chosen manually after inspecting this drive.** It is not a learned or general-purpose blending policy. The early section remains soft; wider viewpoints can expose stretching. Gaussian count is an output characteristic, not proof of visual quality.

### F. Add the moving traffic separately

World Labs generated the static street. It did not generate the traffic motion in this replay.

| Actor | Persistent asset | Motion/registration |
| --- | --- | --- |
| SUV (`hero`) | NVIDIA Asset Harvester Gaussian completion | 97 fitted exposure samples; appearance, heading and motion inspected |
| Dark sedan | Asset Harvester Gaussian completion | 94 track samples |
| Red sedan | Asset Harvester Gaussian completion | 37 track samples; visible only within supported interval |
| Semi | Closed procedural 18 m tractor/trailer GLB | 95 masks, three reviewed rear-wheel correspondences, dimension/heading priors |
| Recording Tesla | Licensed Model 3 Highland GLB, appearance proxy for the 2026 car | 193 samples at 8 Hz from the recorded ego motion, over 24 s |

For the traffic cars, photographed identity crops condition Asset Harvester's multiview generation and lifting; the same completed object-local asset is registered to the track and reused at all times. Unobserved roofs/sides are supplied by the prior. Tracks, scale, heading/front-versus-rear and appearance required separate inspection and corrections. The semi used a procedural asset, not Asset Harvester. The Tesla also was not generated by Atlas.

The interactive URL has **all five actors**. The earlier exported CUDA comparison movies use Tesla plus three cars and omit the semi consistently; their Tesla is a Gaussian surface approximation of the browser GLB. Do not use the movie actor count to infer the interactive scene's contents.

### G. Publish and inspect

Publish the persistent hybrid and actor assets through the Three.js/Spark viewer. Time updates actor transforms; orbit changes the rendering camera. Pausing freezes actors while allowing camera movement. Inspect playback, paused orbit, moving orbit, recorded cameras and the blend crossing.

The selected manifest is [comparison.json](../data/reconstruction/generative-street-002/comparison.json), default world `atlas-hybrid`. The `presentation` link points to `presentation-tesla-final`. The experiment's [results](../data/reconstruction/generative-street-002/RESULTS.md) record accepted and rejected candidates and remaining defects. This was an inspected, manually assembled experiment, not an unattended six-video job.

## 3. Exact current FastAPI recipe

Implementation: [worker](rig_pipeline/worker.py), [processing](rig_pipeline/processing/worker.py), [Atlas provider](rig_pipeline/providers/atlas.py), [provider geometry](rig_pipeline/providers/geometry.py). Recipe identifier: **`tesla-atlas-ego-v2`**.

### A. Upload, queue and prepare

Streamlit at <http://127.0.0.1:8501> uploads six role-labelled files to FastAPI at <http://127.0.0.1:8008>. The default interval is 24 seconds starting at source second four; supported duration is 6–24 seconds. Files are copied and hashed under a new private job directory. SQLite stores the durable queue; a separate single worker claims the job.

Reuse physical camera calibration and the licensed Tesla asset, but derive this job's images, trajectory, masks and world from its uploads. Read original timestamps and SEI motion, rectify cameras, keep actual photograph exposure times, and sample the ego trajectory at 8 Hz. Moving footage without supported telemetry fails; a stationary fallback requires its motion check to pass.

Shared defaults are `data/reconstruction/alignment-002/rig-opencv/model` for lenses and `data/reconstruction/photometric-001/training-input/cameras.json` for mounts. Preparation and PyTorch masking run in separate processes to avoid the local OpenMP runtime conflict.

### B. Automatic static masks

Take up to 18 start/middle/end anchors. Mask R-CNN ResNet50 FPN V2 with COCO_V1 weights detects people, bicycles, cars, motorcycles, buses, trains and trucks (score ≥ 0.35, mask ≥ 0.5). Apply the scaled broad-mask margins, valid-lens masks and projected opaque Tesla-body mask.

Check usable pixels after the exact center 16:9 crop and nearest-neighbor mask resize to 1280×720. Require at least 0.5% known pixels per submitted view and 5% in aggregate; reject fully occluded/crop-empty views. Preserve all ten required contexts: front/back at all three anchors and every other role at the midpoint.

The measured run accepted **15 views** and rejected start right repeater, end right pillar and end right repeater. Those rejections remain recorded; it did not silently relax the threshold.

### C. Three hosted Atlas operations

1. **`atlasChisel`**: accepted posed images and keep masks, 1280×720, depth returned, seed 42, **prompt enhancement enabled**. Save requested prompt and returned `promptUsed`. This produces an empty static street.
2. **`atlasGenerate`**: the same ten-context selection as the route experiment; RGB, depth and confidence; **32 target cameras**, seed 42, depth returned, **prompt enhancement disabled**.
3. **`posedImages2Splats`**: 32 generated posed RGBD frames, **`refine=false`**, prompt enhancement disabled → **524,288-Gaussian draft**.

Target policy v2 uses four equally spaced arc-length stations along the measured ego path. Each has six surrounding headings at 1.6 m above ground, −5° elevation and 85° horizontal FOV (24 views). Add four exact chase and four quarter-orbit views: body-relative eyes `[-7.5,-0.25,3.2]` and `[0.25,-7.5,3.2]`, looking at `[0,0,0.72]`, 65° vertical FOV. Stationary input uses local offsets. This differs from the manually arranged older route targets.

Prompts preserve the observed location, lighting and weather rather than hardcoding San Francisco at night. Appendix B records the exact current strings. Saved submitted requests are preserved on resume; seed 42 is traceability, not a guarantee of bit-identical hosted output.

The orchestrator explicitly calls `build_world(..., quality="draft")`. Although the provider helper supports a refined option, the current API path does not run the earlier local branch or hybrid construction.

### D. Decode, animate and render

Compare the returned geometry to this job's RGBD outputs across 24 proper axis permutations; reject ambiguous coordinate conversion. Decode SPZ into Rig PLY coordinates without applying the origin twice.

Publish **one moving actor: `ego-tesla`**. The actor list in processing is `[actor]`, and its receipt reports `moving_actors: ["ego-tesla"]`. There is no surrounding-vehicle association, Asset Harvester completion, semi registration or traffic-motion stage. Masking traffic removes it from the static evidence; Atlas may still invent or leave stationary vehicles, which are not tracked actors.

Copy the street, licensed Tesla mesh and renderer assets into a self-contained replay. Render the persistent 3D scene locally using Chromium hardware WebGL/Three.js/Spark. Capture exact simulation times, await Gaussian sorting, and encode lossless canvas PNG frames with ffmpeg to H.264 CRF 18, yuv420p, faststart.

Movie: **1280×720, 24 fps, 577 frames**, source times 0–24 inclusive; encoded duration 24.041667 seconds. Publish `video.mp4`, `poster.jpg`, `timings.json` and the interactive replay. File and timing checks do not automatically approve visual quality: review remains a separate step.

### E. What the API currently provides

| Route | Behavior |
| --- | --- |
| `POST /jobs` | Six multipart role files + duration/offset; required `Idempotency-Key` |
| `GET /jobs` | List jobs |
| `GET /jobs/{id}` | Status, stage, timings, warnings, review state and result URLs |
| `POST /jobs/{id}/retry` | Resume failed/interrupted work from saved stages and provider operation IDs |
| `POST /jobs/{id}/review` | Record `approved` or `changes_requested`; does not automatically regenerate |
| `GET /jobs/{id}/artifacts/video.mp4` | Seekable completed movie |
| `GET /jobs/{id}/artifacts/timings.json` | Timing receipt |
| `GET /jobs/{id}/replay/` | Interactive world |

This is a local pilot with durable jobs and private artifact boundaries. Public hosting, accounts and concurrent multi-worker production operation are not implemented. The [README](README.md) contains startup and exact multipart request examples.

## 4. Timing: what the five-minute result actually measured

Fresh job **`d044d9be25234e5ea11ee58cb004432e`** completed in one attempt in **297.99 seconds**. It used the same familiar recording as the earlier experiment, newly uploaded. No earlier street, mask or trajectory output was reused; shared calibration, installed dependencies and the Tesla asset were already available.

| Stage | Seconds |
| --- | ---: |
| API upload, queue and verification | 0.69 |
| Calibrated images and trajectory | 12.29 |
| Masks | 8.67 |
| Conditioning uploads | 51.56 |
| Atlas cleanup | 56.62 |
| Atlas novel-view generation | 74.82 |
| Atlas draft lifting | 49.93 |
| Coordinate checks/publication | 1.27 |
| Rendering, encoding and verification | 40.78 |
| Other orchestration | 1.37 |
| **Total** | **297.99** |

This clock includes API ingress through verified artifacts. It excludes the initial browser-to-Streamlit upload, installation and development. It is one warm local run, not an unfamiliar-drive test or five-minute service guarantee. See [BENCHMARK.md](BENCHMARK.md) and [job timings](../data/rig-pipeline/jobs/d044d9be25234e5ea11ee58cb004432e/artifacts/timings.json).

The older combined recipe additionally required the **986.01-second local refinement**, local generation, traffic completion/registration and manual selection/inspection. There is no comparable measured unattended end-to-end time for that complete recipe. Some experiment stages overlapped, so summing all historical trials would not be its critical-path latency either.

## 5. What must be carried over to reproduce the accepted experience

The missing work is concrete: generate/refine a useful local street branch; select and spatially combine it with route coverage; reconstruct surrounding vehicles as persistent assets on tracks; and evaluate playback/orbit quality before accepting an output. The old boundary and actor corrections are scene-specific and need automation or explicit review for a new drive.

The original hybrid and traffic assets still exist. They were omitted from the automatic recipe, not lost. The current backend/queue/upload/render infrastructure can support a fuller recipe, but its present visual output is not equivalent to the earlier result. Reproducing that quality should be measured first; the existing five-minute result should not be used as its performance claim.

## Appendix A. Exact earlier requested prompts and request records

Full request JSON contains exact camera matrices, intrinsics and input asset references. Keep raw provider records private: they may contain temporary signed URLs. The snippets below copy only prompt text and non-secret recipe information. Paths under `data/` are local ignored evidence, unavailable in a fresh clone.

### Accepted empty-road cleanup

```text
Remove every car, SUV, van, truck, bus, motorcycle, bicycle, cyclist and person from all eighteen views of this same nighttime street, including their wheels, shadows and reflected headlight or tail-light patches. Replace them with the empty continuous asphalt road, lane markings, sidewalks and building surfaces behind them. The resulting street has completely empty travel lanes and curbs: no vehicles, no people and no invented headlights. Preserve the surrounding recognizable architecture, trees, traffic lights, signs and warm night lighting. Maintain one coherent empty street across all camera positions.
```

[Exact generation request](../data/reconstruction/generative-street-002/atlas-cleanup-empty-road/generation-request.json) · [Preparation and camera mapping](../data/reconstruction/generative-street-002/atlas-cleanup-empty-road/preparation.json)

### Route RGBD generation

```text
A quiet and completely empty nighttime San Francisco city street. Continuous asphalt travel lanes and empty curbs, white lane markings, crosswalks, sidewalks, realistic brick and concrete facades, shops, trees, billboards, overhead wires and warm streetlights. The recognizable same street extends across the complete route, with solid coherent buildings and road surfaces, natural night sky and balanced readable lighting. No cars, trucks, people, bicycles or isolated vehicle headlights.
```

[Exact generation request](../data/reconstruction/generative-street-002/atlas-generate-route/generation-request.json) · [Preparation and camera mapping](../data/reconstruction/generative-street-002/atlas-generate-route/preparation.json)

### Local midpoint generation

```text
A beautiful photorealistic nighttime San Francisco city street matching the supplied posed views around this same intersection. Preserve the real road layout, intersections, lane markings, crosswalks, sidewalks, commercial and residential facades, shop fronts, windows, trees, signs, overhead wires and streetlights where observed. Complete unseen building sides and rooftops plausibly, with solid continuous geometry and consistent materials. Retain natural warm street lighting and the night sky, with balanced exposure and readable architectural detail. Travel lanes are empty: no moving cars, SUVs, trucks, cyclists or people, and no invented headlights. The road and curbs contain no vehicles. Do not invent cars or reproduce isolated headlights. This is one stationary coherent world viewed by different cameras, with uninterrupted road and facade surfaces throughout the corridor.
```

[Exact generation request](../data/reconstruction/generative-street-002/atlas-midpoint-centered/generation-request.json) · [Preparation and camera mapping](../data/reconstruction/generative-street-002/atlas-midpoint-centered/preparation.json)

The route hybrid input's exact lifting request is [the draft request](../data/reconstruction/generative-street-002/atlas-generate-route/draft/splats-request.json); the local quality input uses [the refined local request](../data/reconstruction/generative-street-002/atlas-midpoint-centered/splats-request.json). These are different from the rejected full-route refined request.

## Appendix B. Exact current FastAPI requested prompts

### `CLEANUP_PROMPT`

```text
Remove every car, SUV, van, truck, bus, motorcycle, bicycle, cyclist and person from all views of this same street, including their wheels, shadows and reflected headlight or tail-light patches. Fill the masked areas with the empty continuous road, lane markings, sidewalks and building surfaces behind them. Keep travel lanes and curbs empty: no vehicles, people or invented headlights. Preserve the recognizable architecture, road layout, trees, signs, traffic signals, weather, time of day and lighting shown by the input photographs. Maintain one coherent empty street across all camera positions.
```

### `WORLD_PROMPT`

```text
The same recognizable street shown in the reference photographs, with empty road and sidewalks. Complete a beautiful coherent continuous street along the supplied camera route. Preserve the observed architecture, road layout, lane markings, vegetation, signs, weather, time of day and lighting. Solid road and building surfaces, natural distant surroundings, consistent scale and perspective. No vehicles, bicycles, people or isolated vehicle headlights.
```

Cleanup policy v2 enables enhancement, so the provider-returned `promptUsed` is retained alongside the requested text in each job's private records. Generation and lifting use the literal world prompt. The benchmark's sanitized [world receipt](../data/rig-pipeline/jobs/d044d9be25234e5ea11ee58cb004432e/world/receipt.json) records the actual draft output; its [replay manifest](../data/rig-pipeline/jobs/d044d9be25234e5ea11ee58cb004432e/artifacts/replay/worlds.json) records the published actor list.


---

## recipes/r9/NOISE-EXPERIMENTS.md

> Historical experiment record. New jobs support only [R9 Standard and R9 Ultra](../README.md).

# R9 noise-reduction experiments

The user subsequently selected **R9 plus the refined distance Chisel neighborhood with later handover** as the upload default. See the [selected recipe](../r9-refined/README.md). The decisions and timings below retain the original R9 control and the experimental evidence; the composite experiment itself reused an existing R9 field.

The frozen control is [R9](README.md). Run data, camera programs, generated assets and detailed receipts are under ignored `data/rig-pipeline-quality/r9-noise-001/`. A visually worse candidate is retained as evidence, never silently substituted for the working recipe.

## Observed failure

The user-supplied early-night screenshots show smeared road/facades. The turning clip shows broken, granular road surfaces near 23–24 seconds. Both must be judged during translation and paused orbit, including elevated and reverse views. A better still image alone does not establish a better moving world.

Repeated deterministic renders at 24s, 12s and 24s are pixel-identical after the renderer's sort completes. The final road defects therefore persist in the field; they are not solely a temporary sort after scrubbing. Interactive sorting can still produce a brief additional artifact.

## Trials

| Variant | Intervention | Measured result | Decision |
| --- | --- | --- | --- |
| Conservative/strong covariance cleanup | Cap needle axes and locally exceptional footprints; remove weak isolated splats | 1.76–4.47 s construction on night/turn; 42 matched views per world. Early streaks and ending confetti persist. | Rejected as a street repair. |
| Local tangent-plane regularization | Fit nearby sloped planes and adjust supported centers/covariances | Gentle/smooth variants expose more colored speckles. Position-only ablation leaves the ending failure. | Rejected. |
| Renderer controls | MSAA, energy-compensated EWA, sorting, covariance accumulators, radius cap | MSAA improves vehicle edges. EWA1 reduces fine grain but softens useful texture; EWA4 loses more detail. Large road fragments persist. | MSAA enabled in the interactive viewer; other defaults retained. |
| Textured mesh extraction | Atlas `splats2Mesh` from the same combined R9 field, with path-based viewpoints | Corrected fast profile: 66.33 s, 500k faces; stereo quality: 270.35 s, 1M faces. Both make lumpy road surfaces and lose distant scene coverage. | Rejected after matched chase and 24s orbit. |
| Conservative free-space cleanup | Remove density inside the driven Tesla body or contradicted by two separated RGBD observations | Body test and two-view evidence test remove zero points. A weaker single-view test has only one supporting exposure. | No improvement; did not relax evidence to delete visible surfaces. |
| Distance-based local anchor | Replace the temporal middle source bank with actual photographs nearest half travelled distance | Chisel and RGBD drafts improve late road coverage. RGBD has fewer foreground weave artifacts. A full local replacement sacrifices detail near the beginning. | Optional API experiment; R9 default retained. |
| R9 beginning plus distance-based RGBD neighborhood | Fixed 3D spatial blend of the existing refined R9 field and the new local draft | 34.49 s RGBD generation + 38.98 s lifting after shared cleanup; approximately 1 s composition. Matched 24 s moving orbit preserves the cleaner beginning and improves the late crosswalk. Overhead road noise and distant distortion remain. | Useful draft comparison; refined Chisel is cleaner. |
| Distance-based Chisel refinement | Refine the generated local bank and blend it with the existing R9 beginning | 1,035.36 s refinement; 2M local Gaussians. Substantially fewer road fragments at 23–24 s and all six final-time orbit headings. Early foreground preserved by the blend. | Strongest inspected candidate on this turn; not a cross-drive default promotion. |
| Distance-based RGBD refinement | Refine the depth-conditioned local bank | 1,008.70 s refinement; 2M local Gaussians. Smoother road, but road density partially occludes the Tesla at 240°/300° final-time orbit angles. | Rejected as the preferred refined field. |

The MSAA change is modest edge polish. It does not resolve the user's street-quality issue. It applies to newly published replays; frozen earlier publications remain unchanged. The deterministic video renderer already used MSAA.

## Why test the anchor position?

The fresh turning clip travels 28.061 m. At the current 12-second local anchor, it has travelled only 0.0028 m; halfway along the route occurs at approximately 21.685 seconds. The detailed local bank is therefore concentrated near the starting position, while the late-turn view is much farther away. This is a coverage hypothesis, not yet an established explanation of every defect.

The alternative selects actual source exposures by distance travelled, preserves their real poses and timestamps, and keeps start/end observations. A stationary clip keeps its temporal anchor. Read-only checks on all three stored drives agree with the experimental selector: the turning clip selects approximately 21.7 s, the long night drive approximately 9.7 s, and the stationary daylight clip retains 12 s. This checks selection, not visual generalization.

`POST /jobs` accepts `recipe=r9_spatial` for this optional single-neighborhood experiment. Its saved recipe is `rgbd-distance-handover-v5`: eighteen actual start/middle/end sources, explicit six-camera local contexts, Atlas Generate conditioned on RGBD, source exposure correction and fixed spatial handover. It makes the same number of generation stages as the one-neighborhood path. The original R9 remains the omitted-option default. The separate two-neighborhood diagnostic reuses an existing refined R9 field and therefore **is not** evidence that its quality can be produced from a fresh upload at the single-neighborhood cost or latency.

The draft comparison is published at `http://127.0.0.1:8787/`. Its immutable files are in `review-draft/`, with matched movies and source manifests under `stop-go-rgbd-draft/`. Browser inspection verified playback, scrubbing and changed viewpoints while paused at 24 s. The road is more continuous through the turn, but a high overhead view still exposes granular structure.

The refined Chisel comparison is under `stop-go-chisel-refined/`. Its fixed blend retains the original near-road foreground at 0/4/12 s and introduces the new neighborhood through the turn. Distant intersection appearance and signal colors differ even at the beginning; this is not pixel-identical preservation. The remaining defects include flat-looking road texture, smeared crosswalk stripes, leaned poles, a floating boundary fragment and weak vehicle grounding. A source-exposure correction was accepted for Chisel and rejected for RGBD. Both standalone new local fields bury the Tesla in early views, which is why the full-local shortcut is not selected. Detailed model receipts and paired refined sheets are in `motion-anchor/final-results.json` and `motion-anchor/RESULTS.md`.

The fresh optional API run is separate from this two-neighborhood diagnostic. It tests a new single-neighborhood RGBD generation from six uploaded originals, including new masks and traffic tracks. Its latency includes the shared Atlas admission gate; delays before the first recorded HTTP attempt are not model execution time. No completed field, mask or traffic fit is reused from an earlier job.

That run succeeded in **700.259 s**, with the Tesla and three traffic tracks. Its late road is more continuous than the previous R9 comparison, but still has wispy fragments and weak vehicle grounding in orbit. The app reports Ready for review; it has not been automatically approved. See `spatial-integration/fresh-fast-summary.json`, `fresh-fast-result.json` and `fresh-inspection/visual-review.md`.

The complete moving orbit also exposed a failure missed by the final-time stills: the first refined Chisel blend partly buries the Tesla around 19.5–20.5 s. Conservative body-core cleanup removed 1,154 of 2,276,588 Gaussians without fixing the occlusion; it was rejected. The control and the failed cleanup remain in `stop-go-chisel-refined/ego-free-contained/`. This is why a successful late orbit is insufficient for promotion.

A final local-only test moves the same six-metre handover interval later: from **anchor minus 6 m to the anchor**, or **7.8888–13.8888 m** on this drive. The original fields, actor motion and lighting are unchanged. This restores lower-body/wheel visibility at the exact 20 s moving-orbit pose and six paused 20 s angles while retaining the improved 22/24 s chase and 24 s orbit road. The 48 matched diagnostic frames are under `stop-go-chisel-late-handover/inspection/`; construction policy, hashes and results are saved beside them. This is a development-drive coverage adjustment, not a validated universal blend rule.

The final 577-frame moving-orbit movie uses exactly the baseline's 1280×720 camera program and actor tracks. Inspected transition samples at 19/19.5/20/20.5/21/22 s retain vehicle visibility, and the ending road is more continuous. The comparison and orbitable fields are at **http://127.0.0.1:8788/**, published under `review-refined/`; the earlier draft gallery remains unchanged. Live browser testing also found a close 20 s orbit angle with a severe foreground obstruction in both original R9 and the candidate. The new anchor does not solve every inherited floater or free-camera failure. R9 remains the default, and no visual result was automatically approved.

## Mesh compatibility finding

The first mesh trials exposed a coordinate convention mismatch. A standard RUB SPZ roundtrip renders correctly in Spark, while this Atlas mesh endpoint consumes the tested field with an additional X-axis half-turn. Corrected trials re-encoded the source before meshing, retaining the intended anchors and bounds; simply rotating an already generated GLB is not an equivalent control. Receipts preserve both conventions, quantization errors and source hashes. Baked textures also appeared as both base color and emissive color; an unlit derived material avoids double lighting while retaining original geometry and texture bytes. Neither correction rescued the mesh quality. See `mesh/findings.md` in the private run directory.

## Comparison contract

- Freeze source field, source photographs, actor assets and trajectories by hash.
- Use identical camera paths, time, field of view, lighting and dimensions across variants.
- Inspect chase at 0/4/12/20/23/24s and full paused orbits at the failure times; expand promising candidates to a continuous moving orbit and daylight control.
- Check lane-marking continuity, facade detail, occlusion, wheel contact, holes and stability when returning to the same view.
- Record construction, provider wait, download, publication and rendering separately. Reusing a field is not a fresh six-upload generation benchmark.
- Promote only a useful improvement. Preserve R9 and rejected variants so the decision remains reviewable.

The official [Atlas mesh task](https://docs.atlas.worldlabs.ai/api-reference/splats2-mesh) supports a textured GLB reconstructed from rendered views of a splat field. It does not guarantee recovery of real geometry absent from those views. The mesh experiment retains its bounds and quantization changes in engineering receipts.


---

## recipes/wan-world/README.md

# Wan World (experimental)

An independent street recipe with **no World Labs API or World Labs-generated
candidate inputs**. The user requested this replacement on December 1, 2026.

Six calibrated feeds → masked source geometry → controlled Wan completion →
multiview checks and persistent 3D fitting → source-tracked moving traffic.

Wan does not itself replace the complete hosted 3D API. Its role is appearance
and missing-view completion; open local/CUDA reconstruction supplies the
persistent street. R9 Standard and Ultra are retained solely as comparison
controls. The initial pilot is being implemented; visual quality and full-job
latency have not been established. No shared-model training is required for
this pretrained pilot.

[Implementation](../../../reconstruction/wan_world/README.md)


---

## recipes/xiaomi/README.md

# Xiaomi

This experimental recipe starts with **pretrained Wan2.2-TI2V-5B image-to-video inference**, the available base model discussed for the Xiaomi paper route. It uses the official Wan code and weights without training. It is not a run of Xiaomi's unpublished trained model or a reproduction of the whole paper.

The first three-video pilot is complete. See [measured results and visual findings](RESULTS.md). Warm generation took about 4 minutes 40 seconds per five-second clip on an H100; photographic appearance is promising, while recorded camera and traffic motion are not reproduced.

The first pilot generates about five seconds from an original front-camera image for each of three familiar drives: a daytime intersection, daytime stop/restart, and a night turn. Matching original footage is published alongside each generated MP4. We record the exact source exposure, prompt, seed, code/checkpoint revisions, hardware, model-load time, generation time, export time, peak GPU memory, and output hashes. The nominal `1280*704` setting controls pixel area; the input aspect ratio determines actual image-to-video dimensions.

## Recipe contract

- Identifier: `xiaomi_pretrained`; machine-readable settings: [recipe.json](recipe.json).
- Model: [Wan-AI/Wan2.2-TI2V-5B](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B).
- Input: one observed image and a prompt describing the scene and motion. The six source cameras retain their separate identities in the archive; this baseline does not condition jointly on them.
- Output: a generated MP4. It does not export a persistent street, recover measured traffic trajectories, or support a free camera.
- Runtime: one bounded Lambda GPU; no Atlas credits or optimizer updates.
- Private inputs, outputs and receipts: `data/r11-xiaomi/pretrained-001/`.

Use this pilot to judge recognizable buildings and road layout, vehicle identity, motion plausibility, and temporal stability. Generated future motion is not guaranteed to match the recording. These familiar development clips are not a blind generalization test. Compare generation latency separately from environment setup and downloads; a video-generation time is not the end-to-end timing of a six-camera 3D recipe.

The broader [R11 research specification](../../../reconstruction/r11_xiaomi/README.md) describes the still-missing multi-camera controls, WorldRec reconstruction and persistent completion stages. A useful baseline can justify those next steps, but a visually attractive movie alone does not establish the requested moving 3D world.

## Running the baseline

Prepare explicit source selections with `reconstruction/r11_xiaomi/prepare_pretrained.py --selections SELECTIONS.json --output NEW_DIRECTORY`. The JSON contains a `selections` list; each entry supplies `id`, `title`, `sequence` (a prepared sequence JSON), `target_start_seconds` (in the original file), and `prompt`. Existing prepared inputs are never overwritten. Use the resulting input manifest on the CUDA machine with accessible image paths; preserve the input hashes when moving it.

The reusable runner keeps the official model loaded between cases:

```sh
PYTHONPATH=reconstruction python -m r11_xiaomi.run_pretrained \
  --manifest /path/to/inputs/manifest.json \
  --wan-source /path/to/Wan2.2 \
  --checkpoint-dir /path/to/Wan2.2-TI2V-5B \
  --model-revision 921dbaf3f1674a56f47e83fb80a34bac8a8f203e \
  --output /path/to/new-output-directory
```

The pilot pins official source revision `1ea34ff48f87168174e12956e200b1d908b1c5ff` and seed `20261201`. The runner rejects modified tracked upstream source and reused output directories. An exception leaves a failure receipt; it does not become a completed experiment. The H100 pilot uses the model on GPU; lower-memory configurations must record any offload or dtype changes separately.

`r11_xiaomi.publish_pretrained` pairs each returned MP4 with its verified original clip and checks full decode, frame count, frame rate and browser-compatible encoding. `r11_xiaomi.serve_pretrained` serves the explicit publication manifest through a private capability URL. Both expose `--help`.

R9 Standard and R9 Ultra remain the supported FastAPI upload recipes. Xiaomi is run as an explicit experiment until it meets the application output contract and passes comparison.


---

## recipes/xiaomi/RESULTS.md

# Pretrained Xiaomi recipe pilot — December 1, 2026

Three original-frame-conditioned videos completed using the official pretrained **Wan2.2-TI2V-5B** pipeline on one Lambda NVIDIA H100 PCIe 80 GB. This ran no training, LoRA or Atlas operation. It is a Wan video baseline within the Xiaomi research recipe, not Xiaomi's unreleased trained model.

## Measured output and runtime

Every generated movie contains 121 frames at 24 fps (5.042 seconds), encoded as H.264/yuv420p at 1152×768. The official I2V pipeline rounded the original front-camera aspect to its spatial grid under the nominal `1280*704` area setting. Each run used 50 UniPC steps, shift 5, CFG 5 and seed 20261201.

| Familiar development scene | Generation including video decoding | Export |
| --- | ---: | ---: |
| Daytime intersection, segment 0183 | 337.46 s | 3.01 s |
| Downtown traffic, segment 0188 | 280.64 s | 3.48 s |
| Night green-light departure, segment 0106 | 279.90 s | 3.21 s |

Imports took 3.19 s and model initialization 98.96 s. The complete model process for all three clips took **1,013.31 s (16 min 53 s)**, including loading, generation, export and verification. The last two cases reused the loaded model. This clock excludes GPU provisioning, environment installation, checkpoint download/hash verification, transfer and web publication. Initial setup included one repaired PEFT/Diffusers dependency mismatch and slow checkpoint reads from mounted storage. No failed or unattractive generated result was silently replaced.

The first generation peaked at 56.67 GB allocated GPU memory and 66.61 GB reserved. These are measurements of this CUDA run, not a Mac-memory or Mac-latency claim. The inference timings are for five-second videos, not a six-camera persistent-world pipeline.

## Visual findings

Both the primary and independent inspection compared original/generated frames at every second from 0 through 5. The independent inspection additionally sampled each generated video every 0.25 seconds. Full-rate browser playback was not inspected; full decoding and public media transport were verified.

- **Daytime intersection:** photographic road/building surfaces and the distinctive blue/yellow building remain recognizable. The generated camera advances much farther than the recording and produces different traffic. Road text warps, and a reflective hood is invented.
- **Downtown traffic:** the lead hatchback, red lightbar and major facades remain recognizable. The generated view passes the intersection much earlier than the source and changes the adjacent traffic.
- **Night departure:** the lead hatchback and nighttime intersection remain recognizable. The recorded car pulls away and releases its central brake light; the generated car stays closer with a different following path and persistent brake glow.

The consistent positive is **photographic video appearance**. The consistent missing capability is **control of the recorded camera and traffic motion**. The model receives one observed image plus a scene/motion prompt; it does not consume the rest of the recorded trajectory or jointly condition on six views. These familiar scenes do not establish blind generalization.

This pilot exports no persistent geometry and cannot support a freely moving replay camera. It establishes neither an R9 quality win nor a five-minute 3D-world pipeline. R9 Standard and R9 Ultra remain the supported upload recipes.

## Reproducibility and delivery

Official source revision: `1ea34ff48f87168174e12956e200b1d908b1c5ff`. Official checkpoint revision: `921dbaf3f1674a56f47e83fb80a34bac8a8f203e`. The official tracked source was unchanged. The inference runner recorded zero trainable DiT parameters and zero optimizer updates.

Private evidence is under `data/r11-xiaomi/pretrained-001/`: `inputs/manifest.json`, `inputs/input-verification.json`, `evaluation-plan.json`, `outputs/run-remote.json`, per-case `receipt.json`, `inspection/`, cloud environment/setup receipts and `gallery/verification.json`. Original and generated MP4s are paired in the temporary mobile gallery; `gallery/share-url.txt` stores its link. All six MP4s and the complete public ZIP passed hash verification. Original source videos and existing R9 results were not changed.
