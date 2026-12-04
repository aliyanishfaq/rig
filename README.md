# Rig

Rig takes the six camera feeds from a Tesla drive and reconstructs a scene you can play, pause, and explore. Follow the car along its recorded route, stop at an instant, or orbit around the scene to see it from a different viewpoint. The result is an interactive 3D replay and a rendered video.

The idea is to revisit a drive with the freedom of a 3D driving visualization, instead of being limited to the original camera angles.

[Try Rig](https://rigworlds.com) · [Explore published worlds](https://rigworlds.com/explore) · [Run with a coding assistant](AGENTS.md)

## Demo videos

Click a preview to play the video, or open the interactive world to explore it yourself.

| Daytime stop and restart | Daylight hillside | Night turn |
| --- | --- | --- |
| [![Play daytime stop and restart](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/daytime-stop-and-restart/poster.jpg)](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/daytime-stop-and-restart/video.mp4) | [![Play daylight hillside](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/daylight-hillside/poster.jpg)](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/daylight-hillside/video.mp4) | [![Play night turn](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/night-turn/poster.jpg)](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/night-turn/video.mp4) |
| [Watch video](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/daytime-stop-and-restart/video.mp4) · [Explore world](https://rigworlds.com/explore/daytime-stop-and-restart) | [Watch video](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/daylight-hillside/video.mp4) · [Explore world](https://rigworlds.com/explore/daylight-hillside) | [Watch video](https://vq36ykogbxnqgz67.public.blob.vercel-storage.com/launch-v1/night-turn/video.mp4) · [Explore world](https://rigworlds.com/explore/night-turn) |

## What you can do

- **Create a world from a drive.** Upload six synchronized camera clips and follow the processing stages as Rig builds the scene.
- **Explore the result.** Play, pause, scrub through time, and change viewpoints. The street remains a persistent 3D scene while the vehicles move through it.
- **Keep or share your worlds.** Sign in by email to manage your worlds, then choose which completed results to publish to Explore.
- **Run the pipeline yourself.** Use the local API and worker directly, with no web app or sign-in required. [AGENTS.md](AGENTS.md) gives Codex and other coding assistants the commands and checks to follow.

## From six videos to one world

Rig combines observations from the original footage with generative completion. Six outward-facing cameras record much of the surrounding scene, but they cannot capture every surface from every angle. The pipeline fills those gaps and turns the observations into a scene that can be rendered from new viewpoints.

### 1. Start with six camera feeds

Use the six synchronized exterior recordings from the same drive. Together, they show the street ahead, behind, and on both sides of the car.

![Six synchronized Tesla camera feeds showing the same intersection from different angles.](docs/images/six-camera-feeds.png)

### 2. Align the cameras

Rig reads camera timing and available Tesla telemetry, corrects lens distortion, and places each camera on the calibrated vehicle rig. It accounts for differences in exposure timing so the images and vehicle motion share a common coordinate system.

![Camera layout around a Tesla, with each camera linked to its recorded view.](docs/images/camera-layout.png)

### 3. Reconstruct the empty street

The pipeline selects representative frames near the beginning, middle, and end of the interval. It masks moving traffic, people, the recording car, and invalid image regions. World Labs Chisel completes the masked areas to create views of the surrounding street without those objects, with estimated depth for reconstruction.

![Original street frame, object masks, Chisel-completed empty street, and estimated depth.](docs/images/empty-street.png)

### 4. Generate additional viewpoints

From the cleaned photographs and calibrated poses, Chisel generates a bank of 18 views at specified positions and viewing directions. These additional views supply appearance and depth for parts of the world that the original cameras did not directly observe.

![Six cleaned camera views expanded into eighteen generated views at rear, forward, and elevated positions.](docs/images/generated-viewpoints.png)

### 5. Build and refine the 3D scene

World Labs' `posedImages2Splats` operation lifts the generated views into a Gaussian-splat scene. In refined mode, Rig produces a draft first and continues with hosted refinement to improve the reconstructed street.

![Draft and refined 3D street views, with a diagram illustrating refinement of the scene.](docs/images/scene-refinement.png)

### 6. Match the original lighting

The generated street can be darker or have a different color cast from the footage. Rig compares rendered views with the source photographs and applies one shared, bounded exposure correction when it improves agreement across enough cameras. That correction stays consistent as the viewpoint changes.

![Original footage compared with the reconstructed street before and after color matching.](docs/images/color-matching.png)

### 7. Combine street sections

When needed, Rig blends street fields with fixed spatial transitions to cover more of the route. The composition stays in place as you move the camera; it does not change with playback time. Short routes can use the local field alone.

![Route draft and detailed street field combined into one persistent world using a spatial blend.](docs/images/street-blending.png)

### 8. Add moving vehicles back

Rig separately tracks vehicles in the original footage, fits reusable vehicle meshes to their observations, and animates them along their estimated trajectories. The recording Tesla follows its telemetry-derived motion.

![A vehicle tracked in two source frames, its fitted 3D mesh and trajectory, and matching moments in the moving world.](docs/images/moving-vehicles.png)

The output is a persistent street with moving actors—not just a sequence of generated video frames. Pausing freezes the scene in time while leaving the camera free to move.

## Standard and Ultra

| Recipe | What it builds | When to choose it |
| --- | --- | --- |
| [Standard](rig-pipeline/recipes/standard/README.md) | A neighborhood centered around the temporal midpoint of the clip, with source exposure correction and a route-to-local transition where needed. | The baseline for generation and comparisons. |
| [Ultra](rig-pipeline/recipes/ultra/README.md) | The complete Standard world plus a neighborhood centered halfway along the distance travelled, blended in later along the route. Identical stationary views reuse Standard. | The default, for additional coverage along the drive. |

Both recipes use hosted refinement in `hybrid` mode. `fast` produces drafts only; it is an execution option, not a separate recipe. Ultra adds coverage but does not guarantee a better result at every viewpoint. The recipe guides explain the construction, parameters, measured timings, and known limitations.

## Input and requirements

The current pipeline supports **six synchronized original exterior MP4s from a calibrated 2026 Tesla Model 3**:

`front` · `back` · `left_pillar` · `right_pillar` · `left_repeater` · `right_repeater`

Supported intervals are 6–24 seconds. The default is 24 seconds starting four seconds into the source clips. Moving footage requires usable motion telemetry; stationary footage without telemetry must pass the pipeline's motion checks.

Generation uses a **World Labs API key and provider credits**. Running locally also requires camera calibration, model weights, vehicle assets, FFmpeg, Node.js, and a supported browser renderer. Those runtime assets and your source footage are not included in this repository. A fresh clone needs setup before it can generate a world.

Other camera layouts, other physical rigs, and single-camera input need additional implementation and validation.

## Run Rig

### With Codex or another coding assistant

Open this repository in your coding assistant and follow [AGENTS.md](AGENTS.md). It covers environment setup, preflight checks, submitting Standard or Ultra jobs, monitoring progress, resuming failed runs, and exporting the final video and replay.

For example:

> Read AGENTS.md and run Ultra on these six camera clips. Check the camera roles and dependencies first, then save the final video and interactive replay under outputs/.

Provide the six file paths and the interval you want reconstructed. Configure your provider key privately through the documented environment setup.

### With the web app

Follow the [pipeline setup guide](rig-pipeline/README.md) and [frontend setup guide](rig-app/README.md). On the existing Mac setup, start the supervised local stack from the repository root:

```sh
data/tools/rig-pipeline-web-venv/bin/python rig-pipeline/start.py
```

The frontend normally runs on port 3000 and the API on port 8008. The launcher command assumes the documented environments and assets are already installed. See the [deployment guide](rig-pipeline/deploy/README.md) for the hosted backend.

## Project structure

| Path | Purpose |
| --- | --- |
| [`rig-app/`](rig-app/README.md) | Next.js frontend, email sign-in, uploads, interactive viewer, and public Explore. |
| [`rig-pipeline/`](rig-pipeline/README.md) | FastAPI API, durable worker, camera preparation, scene generation, traffic fitting, and replay rendering. |
| [`AGENTS.md`](AGENTS.md) | Instructions for running and working on Rig with a coding assistant. |
| `data/` | Ignored private inputs, calibration, weights, checkpoints, and job state. |
| `outputs/` | Ignored exported videos, portable replays, and local run reports. |

## Current limitations

Rig is a generative reconstruction, not an exact scan. Unseen surfaces are inferred; road markings, buildings, vehicle shapes, and contact with the road can be imperfect. A convincing view from one camera does not guarantee a convincing orbit from another. People and some other objects are not reconstructed as animated actors.

Refined generation can take tens of minutes, depending on provider admission, processing, and refinement. A draft preview can become available before the final world and video are complete.

The goal is a repeatable, coherent result across unfamiliar drives. Wider camera support and consistent quality across routes, lighting, turns, and occlusion remain active work.
