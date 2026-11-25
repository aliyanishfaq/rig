"""Fit and test a six-camera rolling-shutter and clock-offset model on the Mac."""

import argparse
import json
from pathlib import Path

import numpy as np
import pycolmap
from calibration_validation import reserve_observations
from scipy.spatial.transform import Rotation
from telemetry_timing import load_stream, solve_offset
from timed_bundle import optimize
from timed_projection import image_velocity, project


def parameters(pose):
    return np.r_[
        Rotation.from_matrix(pose.rotation.matrix()).as_rotvec(), pose.translation
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--name", default="rig-exposure")
    parser.add_argument("--initial", default="rig-opencv")
    parser.add_argument(
        "--extend-tracks",
        action="store_true",
        help="Match static patches in adjacent training images",
    )
    args = parser.parse_args()
    if any(Path(n).name != n or n in (".", "..") for n in [args.name, args.initial]):
        raise ValueError("Expected directory names")
    output = args.sequence / args.name
    output.mkdir(exist_ok=False)
    s = json.loads((args.sequence / "sequence.json").read_text())
    cams = ["front"] + sorted(set(s["cameras"]) - {"front"})
    initial = args.sequence / args.initial
    before = json.loads((initial / "report.json").read_text())
    m = pycolmap.Reconstruction(initial / "model")
    held = reserve_observations(pycolmap.Reconstruction(initial / "cropped"))
    streams = {c: load_stream(s["cameras"][c]) for c in cams}
    offsets = np.array(
        [
            solve_offset(streams["front"], streams[c])["median_offset_seconds"]
            for c in cams
        ]
    )
    camera_indices = {c: i for i, c in enumerate(cams)}
    images = sorted(m.images.values(), key=lambda im: im.name)
    front = [im for im in images if im.name.startswith("front/")]
    camera_for = {im.name.split("/")[0]: im.camera for im in images}
    samples = {
        str(Path(sample["image"]).relative_to("images")): sample
        for details in s["cameras"].values()
        for sample in details["samples"]
    }
    seconds = np.array([samples[im.name]["time_seconds"] for im in front])
    times = {im.frame_id: i for i, im in enumerate(front)}
    world_to_rig = np.array([parameters(im.frame.rig_from_world) for im in front])
    rig = front[0].frame.rig
    sensor = np.array(
        [
            parameters(rig.sensor_from_rig(camera_for[c].sensor_id))
            if c != "front"
            else np.zeros(6)
            for c in cams
        ]
    )
    lens = np.array([camera_for[c].params for c in cams])
    fisheye = np.array(
        [camera_for[c].model == pycolmap.CameraModelId.OPENCV_FISHEYE for c in cams]
    )
    point_ids = sorted(m.points3D.keys())
    indices = {id: i for i, id in enumerate(point_ids)}
    points = np.array([m.points3D[id].xyz for id in point_ids])
    state = {
        "ego": world_to_rig,
        "sensor": sensor,
        "lens": lens,
        "timing": np.column_stack((offsets, np.zeros(6))),
        "points": points,
    }

    def compile_obs(entries):
        cam = []
        t = []
        pt = []
        uv = []
        offset = []
        row = []
        for point_id, image_id, xy in entries:
            if point_id not in indices:
                continue
            im = m.images[image_id]
            cam.append(camera_indices[im.name.split("/")[0]])
            t.append(times[im.frame_id])
            pt.append(indices[point_id])
            uv.append(xy)
            offset.append(samples[im.name]["nominal_sampling_error_seconds"])
            row.append(xy[1] / im.camera.height - 0.5)
        return tuple(np.array(a) for a in (cam, t, pt, uv, offset, row))

    reserved = {(pid, iid) for pid, iid, _ in held}
    train = compile_obs(
        (pid, el.image_id, m.images[el.image_id].points2D[el.point2D_idx].xy)
        for pid in point_ids
        for el in m.points3D[pid].track.elements
        if (pid, el.image_id) not in reserved
    )
    extra_count = 0
    if args.extend_tracks:
        from calibration_flow import extend_tracks

        extra = list(extend_tracks(args.sequence, m, held))
        extra_count = len(extra)
        if extra_count:
            train = tuple(
                np.concatenate((base, more))
                for base, more in zip(train, compile_obs(extra))
            )
        print("Additional training observations", extra_count, flush=True)
    test = compile_obs(held)
    state, history = optimize(state, train, seconds, fisheye, offsets)
    cam, t, pt, xy, dt, row = test
    pred = project(
        state["ego"],
        state["sensor"],
        state["lens"],
        state["timing"],
        state["points"][pt],
        cam,
        t,
        dt,
        row,
        image_velocity(state["ego"], seconds),
        fisheye,
        require_positive_depth=True,
    )
    errors = np.linalg.norm(pred - xy, axis=1)
    errors = errors[np.isfinite(errors)]
    ratio = float(np.sum(errors <= 3) / len(held))
    retained = len(point_ids) / before["initial_points"]
    passed = ratio >= 0.8 and retained >= 0.6 and len(held) >= 200
    report = {
        "status": "passes_refinement_check" if passed else "rejected_refinement_check",
        "window_seconds": before["window_seconds"],
        "images_by_camera": before["images_by_camera"],
        "initial_points": before["initial_points"],
        "retained_points": len(point_ids),
        "retained_fraction": retained,
        "after_holdout": {
            "reserved_observations": len(held),
            "valid_observations": len(errors),
            "valid_fraction": float(len(errors) / len(held)),
            "fraction_within_3_pixels": ratio,
            "median_pixels": float(np.median(errors)),
            "p90_pixels": float(np.percentile(errors, 90)),
            "scope": "Held out from rigid/timing refinement; observations participated in the initial free-camera sparse solve.",
        },
        "timing_seconds": {
            c: {
                "offset": float(state["timing"][i, 0]),
                "row_readout": float(state["timing"][i, 1]),
                "telemetry_prior_offset": float(offsets[i]),
            }
            for i, c in enumerate(cams)
        },
        "additional_training_observations": extra_count,
        "cost": history,
        "lens": {c: state["lens"][i].tolist() for i, c in enumerate(cams)},
        "metric_scale": False,
    }
    (output / "report.json").write_text(json.dumps(report, indent=2))
    np.savez_compressed(
        output / "parameters.npz",
        **state,
        cameras=np.array(cams),
        seconds=seconds,
        point_ids=np.array(point_ids),
    )
    print(report["after_holdout"], flush=True)


if __name__ == "__main__":
    main()
