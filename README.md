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

## Moving 3D replay research

Open [Street replay](http://127.0.0.1:8765/world) for the 12-second November 23 Model 3 pilot.
Choose a vehicle to center the orbit camera on it. Scrub or step the timeline to compare its
motion with the exact frame used by the detector. Green V labels identify tracks placed in 3D.
A 2D label identifies a detection that currently has no 3D track. The six-camera calibration is provisional.

The [point-cloud prototype](http://127.0.0.1:8765/world/points) and
[camera-local depth preview](http://127.0.0.1:8765/depth) are available for comparison.
Run `npm ci` in `viewer/` after a fresh clone. See
[reconstruction experiments](reconstruction/README.md) for methods, measurements and reproduction.
