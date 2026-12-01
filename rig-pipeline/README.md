# rig-pipeline

A durable Python backend for converting six synchronized exterior Tesla camera
feeds into a persistent 3D street with moving traffic. The two supported recipes
are [Standard](recipes/r9/README.md) and [Ultra](recipes/r9-refined/README.md).
Ultra is the upload default. `hybrid` produces a draft preview followed by hosted
refinement; `fast` produces only the draft. Neither is a third recipe.

## Install and run

From the Rig checkout:

```sh
uv pip install --python data/tools/rig-pipeline-web-venv/bin/python -e './rig-pipeline[api]'
uv pip install --python data/tools/reconstruction-venv/bin/python -e './rig-pipeline[worker]'
npm ci --prefix rig-app
data/tools/rig-pipeline-web-venv/bin/python rig-pipeline/start.py
```

The API extra requires Python 3.11 or newer. The numerical worker supports the
existing Python 3.9 environment without installing the web stack.

The supervised launcher starts the Next.js UI on port 3000, API on 8008, and a
separate durable worker. Ctrl+C stops services owned by this launcher. Existing
unrelated services are left alone. `start.py` is the checkout convenience launcher.
The installed `rig-pipeline --host 127.0.0.1 --port 8008` command runs the API;
`rig-pipeline-worker` runs the worker, and `rig-pipeline-worker --preflight` checks
dependencies without generating a world.

This package still requires the Rig checkout's `reconstruction/` and `viewer/`
modules, the calibrated physical rig, licensed vehicle meshes, local model weights,
World Labs CLI, ffmpeg, Chromium and numerical environment. Installing the wheel
alone does not supply those private assets. Set `RIG_PROJECT_ROOT` to the checkout
when using a non-editable installation. COLMAP and PyTorch remain in separate
subprocesses on macOS. See [processing dependencies](rig_pipeline/processing/README.md).

## Bring your own World Labs key

Paste a key into the masked **World Labs API key** field when uploading. Generation
uses that account's credits. The browser holds it only in component memory, sends
it in the upload body, and clears it after acceptance. It is never stored in browser
local storage. Authenticated uploads require a personal key. Local operator uploads
may omit it and use `WLT_API_KEY` or `WORLDLABS_API_KEY` from the server environment.

The API encrypts each personal key with Fernet into a private job file before
queueing. It is excluded from SQLite job options, source manifests, fingerprints,
public responses and artifacts. Each Standard/Ultra branch resolves its enclosing
job credential; a missing or damaged personal credential fails closed. No process
wide environment is modified. CLI credentials are passed in that subprocess's
environment, never command arguments. CLI logs redact the exact key.

Keys survive failed/interrupted jobs for retries and are deleted after successful
completion. Deleting a job directory also removes its credential. Failed jobs retain
keys until retried successfully or removed by the operator. The deployment master
key defaults to a mode-0600 `.credential-key` under `RIG_PIPELINE_DATA`; use
`RIG_CREDENTIAL_ENCRYPTION_KEY` from a deployment secret manager to keep it separate
from disk backups. Preserve that key across API/worker restarts. Encryption at rest
does not protect against an administrator who can read both the key and ciphertext.
Use HTTPS for hosted browser access; the local API stays on loopback behind the UI.

## Deployment

See [Fly deployment](deploy/README.md) for the Vercel connection, direct uploads,
persistent assets, required secrets and deployment on every push to `main`.

## Package layout

| Module | Responsibility |
| --- | --- |
| `api`, `auth`, `worlds` | HTTP boundary, verified ownership and world publication |
| `store` | SQLite queue, durable state, retry and publication gates |
| `credentials` | Job-scoped encryption and credential lifecycle |
| `worker` | Input verification, concurrent traffic, output verification |
| `processing` | Isolated numerical preparation, actor fitting, replay rendering |
| `providers/client`, `providers/admission` | Resumable Atlas operations and bounded admission retries |
| `providers/hybrid` | Standard orchestration |
| `providers/composite` | Ultra distance neighborhood and composition |
| `recipes` | Only the two accepted immutable recipe identities |

Experimental provider implementations, obsolete recipe manifests, and Streamlit
have been removed. [Research findings](research/README.md) remain documentation
only. Completed historical worlds remain readable. Retired queued jobs fail with a
clear explanation; they cannot resume or silently migrate to a different recipe.
Existing Standard/Ultra checkpoints still enforce their accepted implementation
hashes. Do not bypass a mismatch or regenerate a paid operation to hide it.

## API

`POST /jobs` accepts multipart fields `front`, `back`, `left_pillar`, `right_pillar`,
`left_repeater`, `right_repeater`, `worldlabs_api_key`, `recipe` (`standard` or
`ultra`), `quality` (`hybrid` or `fast`), `duration_seconds` (6–24 in quarter-second
steps), and `offset_seconds` (0–3600). Supply an `Idempotency-Key` header. Uploads
require six distinct MP4s and a ready dependency preflight. Interactive API docs
are at `/docs`. Do not put API keys in URLs or command histories.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Dependency checks and worker heartbeat |
| `GET /jobs`, `GET /jobs/{id}` | Owner's jobs and progress |
| `POST /jobs/{id}/retry` | Resume a supported failed/interrupted job |
| `POST /jobs/{id}/review` | Record approval or requested changes |
| `GET /jobs/{id}/preview/replay/` | Verified draft world |
| `GET /jobs/{id}/replay/` | Verified final world, before movie completion |
| `GET /jobs/{id}/artifacts/video.mp4` | Verified seekable final movie |

SQLite claims, worker locks, immutable request identities and saved operation IDs
protect resumability. Only verified publication directories are served. Original
footage, credentials, provider responses and private logs are never public artifacts.

## Configuration

`RIG_PROJECT_ROOT` locates the checkout. `RIG_PIPELINE_DATA` locates private job data
(default: `data/rig-pipeline`). `RIG_PROCESSING_PYTHON` selects the worker interpreter;
`RIG_API_URL` defaults to `http://127.0.0.1:8008`. `WORLDLABS_CLI` selects the provider
executable. `RIG_ATLAS_SCHEMA` optionally pins an official schema snapshot.
`RIG_ENV_FILE` selects the local operator's private credential file. See the web
app's README for authentication and publication configuration.

## Validation

```sh
PYTHONPATH=rig-pipeline data/tools/rig-pipeline-web-venv/bin/python -m unittest discover -s rig-pipeline/tests
PYTHONPATH=rig-pipeline:reconstruction data/tools/reconstruction-venv/bin/python -m unittest discover -s rig-pipeline/tests/numerical
PYTHONPATH=rig-pipeline:reconstruction data/tools/reconstruction-venv/bin/python -m unittest discover -s rig-pipeline/tests -p test_processing.py
PYTHONPATH=reconstruction data/tools/reconstruction-venv/bin/python -m unittest discover -s reconstruction/tests
PYTHONPATH=viewer python3 -m unittest discover -s viewer/tests
npm test --prefix viewer
npm test --prefix rig-app
npm run typecheck --prefix rig-app
```

Tests use local fixtures and mocked provider operations. A real six-camera run is
needed to measure hosted latency and visual quality. Preserve Standard as the
comparison control; Ultra has not demonstrated a win at every viewpoint or on
arbitrary camera layouts.
