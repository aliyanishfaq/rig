# Rig

Local Tesla recording browser with synchronized camera views.

## Run

Double-click `viewer/Launch Tesla Viewer.command`, or run:

```sh
python3 viewer/server.py --open
```

The viewer runs at http://127.0.0.1:8765 and reads the local archive under `data/`.
Keep the archive folders in place; no footage is uploaded or modified.

## Repository layout

- `viewer/`: application source, launcher, and tests.
- `data/`: private backups, recovered media, disk image, decrypted clips, event index, and reports. This entire directory is ignored by Git.

A fresh clone needs its own local data archive before the viewer can start. The index is expected at `data/Tesla Event Index 2026-11-23/event-index.json`.

## Checks

```sh
cd viewer
python3 -m unittest discover -s tests
npm test
```

Do not force-add files from `data/`. Media extensions are also ignored as a second safeguard.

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

The local archive importer and published 3D viewer currently use pilot-specific paths.
The replay below demonstrates the interaction. End-to-end processing of six new files
is still a development target.

## Moving 3D replay research

Open [Street replay](http://127.0.0.1:8765/world) for the 12-second November 23 Model 3 pilot.
Choose a vehicle to center the orbit camera on it. Scrub or step the timeline to compare its
motion with the exact frame used by the detector. Green V labels identify tracks placed in 3D.
A 2D label identifies a detection that currently has no 3D track. The six-camera calibration is provisional.

The [point-cloud prototype](http://127.0.0.1:8765/world/points) and
[camera-local depth preview](http://127.0.0.1:8765/depth) are available for comparison.
Run `npm ci` in `viewer/` after a fresh clone. See
[reconstruction experiments](reconstruction/README.md) for methods, measurements and reproduction.
