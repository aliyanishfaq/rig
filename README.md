# Rig

Rig turns six synchronized Tesla dashcam feeds into moving 3D worlds you can play, pause and explore.

## Application

- [`rig-app/`](rig-app/README.md): Next.js app, email sign-in, private worlds and public Explore.
- [`rig-pipeline/`](rig-pipeline/README.md): FastAPI API, workers, geometry preparation and replay renderer.
- [`Standard`](rig-pipeline/recipes/standard/README.md) and [`Ultra`](rig-pipeline/recipes/ultra/README.md): supported recipes. Ultra is the upload default.
- [`data/`](rig-pipeline/deploy/README.md): ignored private recordings, calibration, models and checkpoints. A fresh clone requires its own configured runtime assets.
- `outputs/`: ignored exported MP4s, portable replays and local run reports.

To run either recipe directly with Codex, another coding assistant, or a terminal,
follow the [agent-neutral run guide](AGENTS.md). No web app or sign-in is required
for local headless operation.

## Local development

Follow the package READMEs for dependencies and environment configuration, then start from the repository root:

```sh
data/tools/rig-pipeline-web-venv/bin/python rig-pipeline/start.py
```

The app normally uses port 3000 and API port 8008. Verify existing services before starting another instance. See the [deployment guide](rig-pipeline/deploy/README.md) for the hosted backend.

## Checks

```sh
PYTHONPATH=rig-pipeline data/tools/rig-pipeline-web-venv/bin/python -m unittest discover -s rig-pipeline/tests
PYTHONPATH=rig-pipeline data/tools/reconstruction-venv/bin/python -m unittest discover -s rig-pipeline/tests/numerical
PYTHONPATH=rig-pipeline data/tools/reconstruction-venv/bin/python -m unittest discover -s rig-pipeline/tests/geometry
npm test --prefix rig-pipeline
npm test --prefix rig-app
```

The legacy root research and viewer folders have been archived outside the checkout. Their required runtime code now lives inside the pipeline package. Keep `data/` and never force-add private media or credentials.

## Reconstruction target

Given six camera feeds of the same event, Rig should automatically produce a moving 3D
replay that the user can pause and explore. The same software and model weights should
work when the next user supplies footage from another street. Each run estimates that
event’s geometry and motion. A known camera layout can provide a starting calibration,
which the pipeline must verify against the incoming footage. Compare a fixed-weight first
pass with optional, time-limited automatic refinement on the same withheld views.

Evaluate changes on whole recording sessions held out of development. Keep clips from
the same drive or overlapping footage together. Measure how often all six cameras align,
how the rendered street compares with withheld camera images, and whether moving vehicles
stay aligned as the viewpoint changes. Report failures, processing time and compute cost
per event. Score parked events separately. Test a different physical camera setup before
claiming that the system works across vehicles.

The FastAPI pipeline processes six uploaded files. Repeatable high-quality geometry
on unfamiliar drives and other physical camera setups remains a development target.
