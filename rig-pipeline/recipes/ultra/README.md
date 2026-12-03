# Ultra

The selected upload recipe keeps the complete [Standard street](../standard/README.md), adds a Chisel neighborhood centered halfway along travelled distance, and blends into it later. The user selected this composition after inspecting the turning-clip comparison. It improved late-road coverage and vehicle visibility in that comparison, but the fresh upload had mixed results. Distorted structures, weak tire contact and obstructed orbit angles still exist; quality on unfamiliar drives is not established.

## Identity

| Setting | Value |
| --- | --- |
| API recipe | `ultra` (new-upload default) |
| Stored street recipe | `chisel-r9-distance-refined-v6` |
| Application version | `tesla-atlas-traffic-v6` |
| Quality | `hybrid` for both refinements; `fast` for drafts only |
| Standard comparison | Explicit `recipe=standard` |

Open [the local upload app](http://127.0.0.1:3000/), supply the six original camera videos, and choose **Ultra** and **Refined street**. The app submits this recipe explicitly. The [API reference](../../README.md#api) describes uploads, polling, previews and reviews. New streets and traffic tracks are derived from the uploaded files; the worker does not borrow a previous job's scene.

## Construction

1. Extract and rectify the synchronized footage once, preserving original presentation timestamps, camera identities, physical rig calibration and the common metric origin. Retain Standard's temporal start/middle/end bank unchanged. Separately select each camera's actual exposure closest to half the travelled distance, retaining the same endpoint views. Save image, mask, pose and source-frame witnesses for both banks.
2. Mask traffic, the recording car and invalid pixels. Reuse masks and cleaned images only for identical witnessed exposures. Complete the temporal eighteen-view bank with Atlas Chisel; clean only the additional distinct distance exposures. Normally this adds six photographs. A stationary or identical bank explicitly reuses Standard without another neighborhood generation.
3. Build the full Standard branch: one temporal Chisel local generation, local draft and hosted refinement, shared source-derived exposure correction, and the original fixed handover. The Atlas Generate route draft is generated once when that handover uses it. New executions omit it only when the Standard base's exact `full_local_field` policy makes its contribution zero; older accepted executions keep their original behavior. This does not omit the distance neighborhood or change its later handover.
4. Generate the additional distance neighborhood with **Atlas Chisel** from its six real RGB views and calibrated poses. Generate the local camera bank, lift it to a draft, and refine it in parallel with the temporal neighborhood. Check coordinates and apply the same guarded source-exposure correction.
5. Blend the full Standard field into the distance field over the fixed interval **six metres before the distance anchor to the anchor itself**. The blend is spatial and persistent; it does not follow the viewer or change with playback. The beginning of the Standard street remains intact until this fixed transition.
6. Fit moving traffic separately from the same upload, place the Tesla on its telemetry-derived trajectory, and publish a persistent interactive replay plus a movie. The combined draft can be reviewed while refinement continues. Final success requires both requested refinements and verified output artifacts. Asset Harvester is not required.

Request identities and artifact hashes protect checkpoint reuse. Interrupted jobs require the matching processing implementation; upgrading source does not silently migrate their inputs. Existing completed worlds and their accepted recipes stay unchanged.

## Measured quality and timing

A fresh six-camera, 24-second turning-clip upload produced these milestones:

| Milestone | From API ingress |
| --- | ---: |
| Interactive combined draft | 923.958 s (15 min 24 s) |
| Verified draft movie | 971.811 s (16 min 12 s) |
| Completed refined replay and verified movie | 2,071.552 s (34 min 32 s) |

These times include shared provider admission and rate-limit waits. The two
refinements ran concurrently; their durations must not be added. Hosted
refinement and admission dominated, while final publication took 1.00 s and
movie rendering took 74.67 s. Five-minute refined quality and a fresh full-run
stationary Ultra latency have not been demonstrated.

Preparation checks preserved the original Standard images, masks, exposures and
poses. The moving turn used 24 unique source masks across its two banks; the
stationary case reused the identical bank with 18 masks. These checks establish
preparation and reuse behavior, not novel-view quality.

The fresh matched comparison was mixed: Standard had cleaner late-road markings;
Ultra supplied more coverage and detail but also repeated tiles, dark streaks and
spatial color differences. Both retain distorted distant geometry and weak tire
contact. The fixed handover was selected on a familiar turn and requires further
cross-drive evaluation. See [quality results](../../QUALITY.md) for evidence,
measurement scope and limitations.
