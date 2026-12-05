# Rig

## What we are building

People should be able to give Rig dashcam videos of an event and get back a beautiful, moving 3D world of that place. They should be able to play it, pause at any instant, and walk or orbit around the scene. Buildings should stay in place, cars should follow their trajectories, and a pickup should still have a roof when seen from above. Our first supported input is six synchronized exterior feeds from one 2026 Tesla Model 3. The longer-term audience is anyone with dashcam footage. Different camera layouts and single-camera input still need their own implementation and tests.

Optimize for **visual quality, closeness to the real scene, and continuity as the viewpoint changes**. The user prefers a plausible, attractive completion of a missing building facade or car roof to holes, floaters, or collapsing particles. Use diffusion, appearance priors, geometry completion, and sensible lighting when they improve the replay. Keep the ordinary viewing experience focused on the world. Source-versus-generated labels and forensic controls are outside the requested UI. Engineering records can retain provenance and camera comparisons to help diagnose a bad result.

The product milestone is a repeatable result on multiple unfamiliar drives. Evaluate the surrounding street and moving vehicles together, including during translation and elevated orbits.

## Scope and repository rules

This guide is for any coding assistant or human operator running Rig directly from
the repository. The web app is optional. Use the supported pipeline rather than
inventing a new reconstruction script or calling provider stages out of order.

- Work in this checkout and inspect `git status --short` before editing. Preserve unrelated changes.
- `rig-app/` is the Next.js product. `rig-pipeline/` contains the API, durable worker, geometry, provider adapters and replay renderer.
- Root `reconstruction/` and `viewer/` were retired. Do not recreate dependencies on them or revive retired recipes.
- `data/` is ignored private storage for inputs, calibration, model weights, queue state and checkpoints. `outputs/` is ignored storage for final MP4s, replay copies and local run reports. Neither belongs in a commit.
- Original clips are immutable. Read them in place; write each new job and exported result into a new directory. Never substitute another drive's street or traffic for a requested reconstruction.
- Never print or commit keys, environment files, personal footage, signed URLs or provider receipts. Use environment variables or an ignored private credential file. Do not ask users to paste credentials into chat.
- Do not publish a world, deploy, push, or delete data unless requested. Running a requested recipe permits its ordinary provider calls; avoid extra paid experiments or duplicate submissions.

## Choose the recipe and interval

Read [Standard](rig-pipeline/recipes/standard/README.md),
[Ultra](rig-pipeline/recipes/ultra/README.md), and the
[recipe index](rig-pipeline/recipes/README.md). For changes to the method, also read
[current quality results](rig-pipeline/QUALITY.md).

| Setting | Standard | Ultra |
| --- | --- | --- |
| API `recipe` | `standard` | `ultra` |
| Stored street identity | `chisel-exposure-handover-v4` | `chisel-r9-distance-refined-v6` |
| Construction | Temporal-middle Chisel neighborhood, hosted refinement, source exposure correction and fixed route-to-local handover | Full Standard plus a neighborhood centered halfway along travelled distance, with a later fixed spatial blend |
| Default `quality` | `hybrid` | `hybrid` |

Ultra is the default when the user does not specify a recipe. Explicitly submit the
chosen name anyway. Both recipes include hosted refinement in `hybrid` mode.
`fast` is draft-only execution of the chosen recipe, not a third recipe. Use it
only when a draft is requested. Do not describe a fast result as refined.

The default interval is 24 seconds starting at source second 4. Supported durations
are 6–24 seconds in 0.25-second increments; offsets are 0–3600 seconds. Check all
six recordings cover the requested interval, with preparation sampling headroom
(the extractor requests duration plus 0.125 seconds). Choose a valid shorter
interval if needed and explain the choice. Do not silently discard an event the
user wanted included.

Required camera roles are `front`, `back`, `left_pillar`, `right_pillar`,
`left_repeater`, `right_repeater`. Use six distinct synchronized original MP4s from
the same event. Check camera filenames and metadata; ask if identities cannot be
established. Do not guess based only on upload order. Current calibration is for
one physical 2026 Tesla Model 3. Other rigs require their own calibration and
validation; single-camera footage is not supported. Moving input uses Tesla SEI
telemetry. Missing telemetry is only accepted when the stationary-motion checks
pass; do not fabricate poses or bypass validation.

## Prerequisites: inspect before installing or generating

1. Check existing processes and ports. Reuse an appropriate local API/worker; do not restart an unrelated service or an active job.
2. Verify Python environments, Node, `ffmpeg`, `ffprobe`, Chromium/Chrome and World Labs CLI. The API requires Python 3.11 or newer. The existing numerical interpreter can be Python 3.9; keep COLMAP preparation and PyTorch inference in separate subprocesses on macOS.
3. Install the pipeline's renderer dependencies with `npm ci --prefix rig-pipeline`. No frontend installation is necessary for headless generation.
4. Verify private calibration, model caches and licensed assets. A fresh clone alone is **not** ready for generation. Do not claim bootstrap is complete because a package installs.
5. Check a World Labs key is available and the user understands generation uses provider credits. Never expose its value in diagnostics.

Existing Mac environments can be prepared from the repository root with:

```sh
uv pip install --python data/tools/rig-pipeline-web-venv/bin/python -e './rig-pipeline[api]'
uv pip install --python data/tools/reconstruction-venv/bin/python -e './rig-pipeline[worker]'
npm ci --prefix rig-pipeline
```

These commands assume the environments already exist. For a new machine, create
appropriate environments with `uv venv --python 3.12 PATH`, then install the API and
worker packages. The `worker` extra is not the full numerical environment:
`rig-pipeline/requirements-linux.txt` and `rig-pipeline/Dockerfile` specify the
Linux reference stack, including separate CPU torch/torchvision installation.
Do not blindly apply Linux-specific installation steps to macOS. The Dockerfile
also pins `@worldlabsai/cli@0.6.0`. Use its setup as the reference for a clean Linux
host, and [deployment bootstrap](rig-pipeline/deploy/README.md) for asset layout.
Do not provision or deploy cloud resources merely to run this guide.

Required assets, relative to the checkout unless overridden:

| Dependency | Default / configuration |
| --- | --- |
| COLMAP lens model | `data/reconstruction/alignment-002/rig-opencv/model/`; `RIG_PIPELINE_LENSES` |
| Camera mounts | `data/reconstruction/photometric-001/training-input/cameras.json`; `RIG_PIPELINE_MOUNTS` |
| Ego vehicle | `data/assets/pipeline/tesla-model3-highland.glb`; `RIG_PIPELINE_EGO_ASSET` |
| Vehicle attribution | `data/assets/pipeline/CREDITS.md`; `RIG_PIPELINE_CREDITS` |
| Three/Spark vendor bundle | `data/assets/pipeline/vendor/`; `RIG_PIPELINE_VENDOR` |
| Traffic assets and manifests | `data/assets/pipeline/traffic/`; `RIG_PIPELINE_TRAFFIC_ASSETS` |
| Browser executable | Auto-detected on the Mac; explicitly set `RIG_PIPELINE_CHROME` elsewhere |
| Model caches | `data/models/torch` and `data/models/huggingface` |
| Pinned body classifier | `google/siglip-base-patch16-224`, revision `7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed` |

The preflight checks exact required files and numerical imports. The image download
script is Linux-image-specific and writes `/opt/models`; inspect it before using it
elsewhere. Do not replace missing calibrated assets with arbitrary placeholders.
Preserve third-party license notices when copying assets or distributing replays.

## Run without the web app

Use a dedicated local queue so an agent run cannot claim another application's
queued jobs. Run the following exports in **both** API and worker terminals, from
the repository root. If reusing a service, inspect its settings instead of changing
its auth mode or queue. The example uses port 8010 to avoid the usual app API port
8008; first check 8010 is free and choose another port consistently if necessary.

```sh
export RIG_PROJECT_ROOT="$PWD"
export PYTHONPATH="$PWD/rig-pipeline"
export RIG_PIPELINE_DATA="$PWD/data/rig-agent-runs"
export RIG_PROCESSING_PYTHON="$PWD/data/tools/reconstruction-venv/bin/python"
export RIG_API_URL="http://127.0.0.1:8010"
export RIG_AUTH_MODE="local"
export RIG_ENV_FILE="$PWD/.env"
mkdir -p outputs
```

`RIG_AUTH_MODE=local` needs no Google sign-in or Supabase. Bind only to loopback;
never expose this mode on a public interface. Hosted authenticated operation is
separate and must retain verified user sessions.

The provider reads `WLT_API_KEY` or `WORLDLABS_API_KEY` from the process environment
or the private file selected by `RIG_ENV_FILE`. That file is used to read the
provider key; it is not a general dotenv loader for the exports above. In local
mode the upload may omit `worldlabs_api_key` and use this operator credential.
For authenticated uploads, a job-specific personal key is required instead.

Check dependencies before submission (this checks readiness, not a generation):

```sh
data/tools/rig-pipeline-web-venv/bin/python -m rig_pipeline.worker --preflight
```

If readiness is false, fix the named dependency and retry preflight. Do not bypass
it. Then start two managed foreground processes in separate terminals or sessions
that remain alive while the job runs:

```sh
# Terminal A, with the common exports:
data/tools/rig-pipeline-web-venv/bin/rig-pipeline --host 127.0.0.1 --port 8010
# Terminal B, with the same exports:
data/tools/rig-pipeline-web-venv/bin/python -m rig_pipeline.worker
```

Keep exactly one worker per queue. Its lock prevents
concurrent workers. `--once` processes at most one queued job and can exit before
an upload arrives, so the continuous worker is preferable for this workflow.

```sh
curl --fail --silent --show-error "$RIG_API_URL/health"
```

Require both `worker_alive: true` and `preflight.ready: true`. `/health/live` alone
only proves the API process is reachable. Keep process/session identifiers so you
can inspect logs or stop only the services you started. Never kill all Python or
Node processes. The web alternative is the supervised `rig-pipeline/start.py`
launcher documented in the package README; do not run both stacks accidentally.

## Submit exactly one durable job

Set the six paths to the user's original recordings. `RIG_RUN_LABEL` is a unique,
filesystem-safe descriptive label, for example `turn-standard-20261201-01`.
Choose `standard` or `ultra` explicitly. Keep the same idempotency key when retrying
an uncertain HTTP submission; use a new run directory and key for a different
recipe, interval or set of clips. Repeated submission with new keys can incur
additional generation charges.

```sh
export RIG_RUN_LABEL="turn-standard-20261201-01"
export RIG_RECIPE="standard"  # use ultra for Ultra
export RIG_FRONT="/absolute/path/front.mp4"
export RIG_BACK="/absolute/path/back.mp4"
export RIG_LEFT_PILLAR="/absolute/path/left_pillar.mp4"
export RIG_RIGHT_PILLAR="/absolute/path/right_pillar.mp4"
export RIG_LEFT_REPEATER="/absolute/path/left_repeater.mp4"
export RIG_RIGHT_REPEATER="/absolute/path/right_repeater.mp4"
mkdir -p "outputs/$RIG_RUN_LABEL"
```

Submit using the API interpreter (httpx is already a package dependency). Adjust
duration and offset only after inspecting the source interval. This example uses
the local operator key and does not print credentials:

```sh
data/tools/rig-pipeline-web-venv/bin/python - <<'PYTHON'
from contextlib import ExitStack
from pathlib import Path
import json, os, uuid
import httpx

out = Path("outputs") / os.environ["RIG_RUN_LABEL"]
key_file = out / "idempotency-key.txt"
if not key_file.exists():
    key_file.write_text(str(uuid.uuid4()))
roles = ("front", "back", "left_pillar", "right_pillar", "left_repeater", "right_repeater")
with ExitStack() as stack:
    files = {}
    for role in roles:
        source = Path(os.environ["RIG_" + role.upper()]).resolve(strict=True)
        files[role] = (source.name, stack.enter_context(source.open("rb")), "video/mp4")
    response = httpx.post(
        os.environ["RIG_API_URL"] + "/jobs",
        headers={"Idempotency-Key": key_file.read_text().strip()},
        files=files,
        data={"recipe": os.environ["RIG_RECIPE"], "quality": "hybrid",
              "duration_seconds": "24", "offset_seconds": "4"},
        timeout=httpx.Timeout(3600, connect=10),
    )
    response.raise_for_status()
job = response.json()
(out / "job.json").write_text(json.dumps(job, indent=2) + "\n")
(out / "job-id.txt").write_text(job["id"])
print("Accepted job:", job["id"], "status:", job["status"])
PYTHON
```

A response timeout does not prove the job failed to enter the queue. Reuse the
saved idempotency key, inspect `GET /jobs`, and avoid a second independent upload.
Never edit SQLite directly to create or advance jobs.

## Follow progress and resume failures

```sh
RIG_JOB_ID=$(cat "outputs/$RIG_RUN_LABEL/job-id.txt")
curl --fail --silent --show-error "$RIG_API_URL/jobs/$RIG_JOB_ID" \
  -o "outputs/$RIG_RUN_LABEL/status.json"
```

Inspect `status`, `active_stages`, `stages`, `error`, `preview_artifacts` and
`artifacts`. Poll roughly every 15–30 seconds while actively supervising; give
concise progress updates when stages change. Do not confuse a draft preview,
final replay readiness, and completed video encoding. The job can expose a replay
before it reaches `succeeded`. A worker process exiting with code zero does not
prove the job succeeded: read the persisted job status.

Hosted refinement and admission waits can take tens of minutes. Historical fresh
Ultra took about 34 minutes; that is not a time guarantee. Do not cancel a healthy
job simply because it exceeds a guessed ETA. If stuck, inspect heartbeat, stage
timing, provider admission and private failure logs without printing secrets.

For `failed` or `interrupted`, diagnose the cause, fix it, then resume the same job:

```sh
curl --fail --silent --show-error -X POST "$RIG_API_URL/jobs/$RIG_JOB_ID/retry"
```

Keep original files, job directories, encryption keys, operation IDs and accepted
implementation fingerprints. Retry is designed to reuse saved preparation and
provider operations. Do not delete checkpoints, override hash mismatches or change
recipes inside an existing job. A code-version mismatch requires the accepted
version for resume or an explicitly chosen new run. Do not repeatedly retry missing
credits, invalid credentials or unsupported inputs without resolving the cause.

## Collect and verify outputs

After `status == "succeeded"`, download the final movie and timing receipt:

```sh
curl --fail --silent --show-error "$RIG_API_URL/jobs/$RIG_JOB_ID/artifacts/video.mp4" \
  -o "outputs/$RIG_RUN_LABEL/video.mp4"
curl --fail --silent --show-error "$RIG_API_URL/jobs/$RIG_JOB_ID/artifacts/timings.json" \
  -o "outputs/$RIG_RUN_LABEL/timings.json"
ffprobe -v error -show_entries format=duration:stream=codec_name,width,height \
  -of json "outputs/$RIG_RUN_LABEL/video.mp4"
```

Use the returned `artifacts.replay_url` to open the interactive world. For an offline
local copy, copy the **entire** verified directory
`$RIG_PIPELINE_DATA/jobs/$RIG_JOB_ID/artifacts/replay/` into a fresh
`outputs/$RIG_RUN_LABEL/replay/` directory, retaining its vendor files, fields,
assets and credits. Serve that copy over HTTP, for example with
`python3 -m http.server 8011 --bind 127.0.0.1 --directory "outputs/$RIG_RUN_LABEL/replay"`
after checking the port. Do not use `file://` or copy only `index.html`.

Watch the movie and inspect the real replay: play, pause, scrub, orbit around a
vehicle, look from above, translate across the street and resume. Geometry must
remain fixed while paused; cars should follow their tracks without unsupported
jumps. Inspect road markings, buildings, missing roofs, floaters, contact and
occlusion. Successful processing is not proof of good visual quality. Report
visible failures honestly. A generated 2D movie alone is not a persistent 3D world.

Save a brief `outputs/$RIG_RUN_LABEL/run.md` with job ID, recipe, quality, interval,
input identities/hashes (no keys), code revision/dirty state, readiness and timing,
retry/reuse details, final paths and observed quality. Record API acceptance,
preview readiness, final replay readiness and completed movie separately.
Do not sum overlapping stage durations. Deliver links to the movie and replay and
state any incomplete output or limitations. Publishing to Explore is a separate
explicit user action.

## Changing or evaluating the recipes

Preserve Standard as the control. Do not silently replace its handover, smoothing,
mask policy or exposure correction with a rejected experiment. Ultra adds coverage
but is not guaranteed to improve every viewpoint. Both use persistent spatial
composition, not camera-following replacements.

Keep camera poses, field of view, time and framing identical for comparisons.
Test several drives and lighting conditions, turns, stationary footage and paused
orbits. Reserve complete recording sessions for blind evaluation, separate from
familiar development drives. Keep all overlapping clips and views of an event on one side
of the split. Reserved photos must not enter generation, training, pose selection
or appearance alignment. Record private provenance and assess each failed drive.

Local CPU/Metal processing and hosted World Labs calls are the normal path for
Standard and Ultra. Do not mix COLMAP and torch in the same process on macOS.

## Checks after code changes

Run the suites relevant to the edit; documentation-only changes need command and
link validation, not a paid reconstruction. Pipeline runtime changes require:

```sh
npm run check --prefix rig-pipeline
uvx ruff check rig-pipeline/rig_pipeline
```

For frontend changes use `rig-app/README.md`. A new scene also requires visual
play/pause/scrub/orbit verification with actual assets. Unit tests and healthy
servers do not replace a completed six-clip staging run before a runtime migration
is deployed. Finish active jobs before upgrading their processing implementation.

## Learned User Preferences

- Do not attribute commits to Cursor. Omit `Co-authored-by: Cursor` trailers so repository history shows only the user.
- In public copy, say "coding agent" rather than naming a specific assistant such as Codex.

## Learned Workspace Facts

- The public description of Rig leads with inspiration from the reality views in Tesla's V15 self-driving software.
