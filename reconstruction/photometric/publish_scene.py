"""Package trained Gaussian assets for Rig's existing timeline and orbit controls."""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np


def publish(run, fitted, replay, output, street_viewer, spark, actor_run, view_file):
    output.mkdir(parents=True, exist_ok=True)
    vendor, recording = output / "vendor", output / "recording"
    vendor.mkdir(exist_ok=True)
    recording.mkdir(exist_ok=True)
    app = street_viewer / "app"
    for name in [
        "replay-app.js",
        "replay-assets.js",
        "replay-reference.js",
        "replay-sampling.js",
        "replay.css",
        "depth.css",
    ]:
        shutil.copyfile(app / name, output / name)
    shutil.copyfile(app / "replay-scene.js", output / "mesh-replay-scene.js")
    shutil.copyfile(
        Path(__file__).with_name("browser_field.js"), output / "replay-scene.js"
    )
    three = street_viewer / "node_modules/three"
    for name in ["three.core.js", "three.module.js"]:
        shutil.copyfile(three / "build" / name, vendor / name)
    controls = vendor / "addons/controls"
    controls.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        three / "examples/jsm/controls/OrbitControls.js", controls / "OrbitControls.js"
    )
    postprocessing = vendor / "addons/postprocessing"
    postprocessing.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        three / "examples/jsm/postprocessing/Pass.js", postprocessing / "Pass.js"
    )
    shutil.copyfile(spark / "dist/spark.module.js", vendor / "spark.module.js")
    for package, label in ((three, "three"), (spark, "spark")):
        for license in package.glob("LICENSE*"):
            if license.is_file():
                shutil.copyfile(license, vendor / (label + "-" + license.name))
    html = (
        (app / "replay.html")
        .read_text()
        .replace('href="/"', 'href="http://127.0.0.1:8765/"')
        .replace('href="/world/points"', 'href="http://127.0.0.1:8765/world/points"')
    )
    html = html.replace("Street replay</h1>", "Learned street replay</h1>").replace(
        "Road and building textures come from the footage. Gaps show missing coverage. Vehicle shapes are\n            approximate.",
        "Static surfaces and the turning SUV were fitted to recorded images. Empty areas have limited camera coverage.",
    )
    (output / "replay.html").write_text(html)
    api = output / "api"
    api.mkdir(exist_ok=True)
    (api / "replay").write_text(json.dumps({"base": "/recording/"}))
    for name in ["scene.json", "observations.json"]:
        shutil.copyfile(replay / name, recording / name)
    shutil.copytree(replay / "reference", recording / "reference", dirs_exist_ok=True)
    track_id = json.loads((actor_run / "training-input/cameras.json").read_text())[
        "actor"
    ]
    tracks = json.loads((replay / "tracks/manifest.json").read_text())
    track = next(t for t in tracks["tracks"] if t["id"] == track_id)
    track["representation"] = (
        "Appearance and shape fitted to moving-camera observations."
    )
    samples = {s["t"]: s for s in track["samples"]}
    middle = min(samples, key=lambda t: abs(t - (min(samples) + max(samples)) / 2))
    prior = track["preferred_view"]
    track["preferred_view"] = {**prior, "t": middle}
    world = json.loads((run / "training-input/cameras.json").read_text())["world"][
        "from_legacy_display"
    ]
    if view_file is not None:
        entry = min(
            json.loads(view_file.read_text()), key=lambda v: abs(v["t"] - middle)
        )
        eye = (np.linalg.inv(world) @ np.array([*np.asarray(entry["c2w"])[:3, 3], 1]))[
            :3
        ]
        offset = (
            eye - np.asarray(samples[middle]["position"]) - np.array([0.0, 0.55, 0.0])
        )
        yaw = samples[middle]["yaw"]
        co, si = np.cos(yaw), np.sin(yaw)
        rotation = np.array([[co, 0, si], [0, 1, 0], [-si, 0, co]])
        track["preferred_view"]["direction"] = (
            rotation.T @ (offset / np.linalg.norm(offset))
        ).tolist()
    field = {
        "static": "street.ply",
        "actor": "vehicle.ply",
        "track": track,
        "max_gap": tracks["max_interpolation_gap_seconds"],
        "meters_per_display_unit": tracks["scale"]["meters_per_display_unit"],
        "world_from_display": world,
    }
    (recording / "fields.json").write_text(json.dumps(field, separators=(",", ":")))
    shutil.copyfile(fitted / "scene.ply", recording / field["static"])
    shutil.copyfile(actor_run / "trained/actor.ply", recording / field["actor"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("run", "fit", "replay", "output", "street_viewer", "spark"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--actor-run", type=Path, required=True)
    parser.add_argument("--orbit-cameras", type=Path)
    args = parser.parse_args()
    publish(
        args.run,
        args.fit,
        args.replay,
        args.output,
        args.street_viewer,
        args.spark,
        args.actor_run,
        args.orbit_cameras,
    )
