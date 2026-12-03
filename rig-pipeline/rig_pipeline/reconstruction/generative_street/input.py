"""Export training-only surround banks before expensive depth/actor perception.

Uses the same common-exposure optical-center origin as world_refinement.bundle.
Image bytes are decoded into real PNG files; no geometric image warp is added.
"""

import argparse
import copy
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial.transform import Rotation

from rig_pipeline.reconstruction.generative_street.prepare import CAMERAS, sha256, validate_pose
from rig_pipeline.reconstruction.world_refinement.bundle import centered_rig, shift_pose


def calibration(rig):
    origin = centered_rig(rig)
    cameras = {}
    for name, camera in rig["cameras"].items():
        cameras[name] = {
            "K": camera["K"], "mount": camera["mount"],
            "frames": [{"tick": f["tick"], "t": f["seconds"],
                        "source_frame": f["source_frame"],
                        "c2w": shift_pose(f["c2w"], origin)}
                       for f in camera["frames"]],
        }
    return {"event": rig["event"], "segment": rig["segment"],
            "width": rig["width"], "height": rig["height"],
            "tick_hz": rig["tick_hz"], "context_ticks": rig["context_ticks"],
            "evaluation_ticks": rig["target_ticks"][::4],
            "world_origin": origin.tolist(),
            "origin_basis": "Centroid of six fixed optical centers at first front exposure",
            "axes": "x forward, y left, z up, metres", "motion": rig["motion"],
            "cameras": cameras}


def render_calibration(observed, duration=24.0, sample_hz=8):
    """Virtual synchronized cameras; never relabel actual photograph exposures."""
    front = observed["cameras"]["front"]
    frames = sorted(front["frames"], key=lambda f: f["t"])
    times = np.array([f["t"] for f in frames])
    if len(times) < 2 or np.any(np.diff(times) <= 0):
        raise ValueError("Front exposures must have distinct increasing times")
    requested = np.arange(round(duration * sample_hz) + 1) / sample_hz
    if times[0] - requested[0] > .003 or requested[-1] - times[-1] > .003:
        raise ValueError("Virtual playback would extrapolate more than 3 milliseconds")
    inverse_mount = np.linalg.inv(front["mount"])
    physical = np.array([np.asarray(f["c2w"]) @ inverse_mount for f in frames])
    result = copy.deepcopy(observed)
    result.update(duration_seconds=duration, render_sample_hz=sample_hz,
                  camera_time_basis="Virtual synchronized rig cameras at common playback times; these are not source-photo exposure times",
                  interpolation="Linear physical-rig translation and shortest-arc rotation between actual front-exposure poses; boundary extrapolation limited to 3 milliseconds")
    result["actual_photo_calibration_preserved"] = True
    virtual = []
    for t in requested:
        upper = int(np.clip(np.searchsorted(times, t), 1, len(times) - 1))
        lower = upper - 1
        fraction = (t - times[lower]) / (times[upper] - times[lower])
        a, b = physical[lower], physical[upper]
        first = Rotation.from_matrix(a[:3, :3])
        relative = first.inv() * Rotation.from_matrix(b[:3, :3])
        pose = np.eye(4)
        pose[:3, :3] = (first * Rotation.from_rotvec(relative.as_rotvec() * fraction)).as_matrix()
        pose[:3, 3] = a[:3, 3] * (1 - fraction) + b[:3, 3] * fraction
        virtual.append(pose)
    for name, camera in result["cameras"].items():
        mount = np.asarray(camera["mount"])
        camera["frames"] = [{"t": float(t), "tick": i, "c2w": (pose @ mount).tolist(), "virtual": True}
                            for i, (t, pose) in enumerate(zip(requested, virtual))]
    return result


def export(archive, sequence, output, sample=96, multi_samples=(0, 96, 192)):
    archive, sequence, output = [Path(p).resolve() for p in (archive, sequence, output)]
    if output.exists():
        raise FileExistsError(output)
    rig = json.loads((archive / "rig.json").read_text())
    provenance = json.loads((sequence / "sequence.json").read_text())
    selected = {sample, *multi_samples}
    if not selected <= set(rig["context_ticks"]) or selected & set(rig["target_ticks"]):
        raise ValueError("Every requested sample must be a training context tick")
    centered = calibration(rig)
    output.mkdir(parents=True)
    views = []
    for bank, ticks in (("single", [sample]), ("multitime", sorted(set(multi_samples)))):
        bank_dir = output / bank
        for folder in ("images", "valid"):
            (bank_dir / folder).mkdir(parents=True)
        cameras = {}
        prior = {"num_cameras": len(ticks) * 6, "extrinsics": [], "intrinsics": []}
        for tick in ticks:
            for name in CAMERAS:
                identifier = f"{tick:03}-{name}"
                camera = centered["cameras"][name]
                frame = next(f for f in camera["frames"] if f["tick"] == tick)
                evidence = next(f for f in provenance["cameras"][name]["samples"]
                                if f["sample_id"] == tick)
                if evidence["source_frame_index"] != frame["source_frame"]:
                    raise ValueError("Source exposure identity changed")
                K, pose = validate_pose(camera["K"], frame["c2w"])
                source = archive / "inputs" / name / f"{tick:03}.jpg"
                destination = bank_dir / "images" / f"{identifier}.png"
                Image.open(source).convert("RGB").save(destination)
                valid = bank_dir / "valid" / f"{identifier}.png"
                valid.write_bytes((archive / f"valid-{name}.png").read_bytes())
                cameras[identifier] = {"extrinsic": np.linalg.inv(pose).tolist(), "intrinsic": K.tolist()}
                prior["extrinsics"].append({"camera_id": identifier, "matrix": pose.tolist()})
                prior["intrinsics"].append({"camera_id": identifier, "matrix": K.tolist()})
                forward = pose[:3, 2]
                views.append({"bank": bank, "id": identifier, "camera": name,
                              "sample": tick, "split": "train", "sequence_seconds": frame["t"],
                              "nominal_sequence_seconds": tick / rig["tick_hz"],
                              "source_mp4_pts_seconds": evidence["source_pts_seconds"],
                              "source_frame_index": frame["source_frame"],
                              "source_frame_sha256": evidence["sha256"],
                              "rectified_source_sha256": sha256(source),
                              "source_video": provenance["cameras"][name]["source_relative_to_repo"],
                              "width": rig["width"], "height": rig["height"],
                              "K": K.tolist(), "c2w": pose.tolist(),
                              "azimuth_degrees": float(np.degrees(np.arctan2(forward[1], forward[0]))),
                              "elevation_degrees": float(np.degrees(np.arcsin(forward[2]))),
                              "image": {"path": str(destination.relative_to(output)), "sha256": sha256(destination)},
                              "valid": {"path": str(valid.relative_to(output)), "sha256": sha256(valid)}})
        (bank_dir / "cameras.json").write_text(json.dumps(cameras, indent=2) + "\n")
        (bank_dir / "camera_prior.json").write_text(json.dumps(prior, indent=2) + "\n")
    world = {key: centered[key] for key in ("axes", "world_origin", "origin_basis", "motion")}
    manifest = {"schema_version": 1, "event": rig["event"], "segment": rig["segment"],
                "single_sample": sample, "multitime_samples": sorted(set(multi_samples)),
                "source_archive": str(archive), "source_sequence": str(sequence),
                "source_rig_sha256": sha256(archive / "rig.json"),
                "source_sequence_sha256": sha256(sequence / "sequence.json"),
                "world": world, "pose_note": "Fixed-rig estimates composed at each actual exposure; one shared translation exactly matches world_refinement.bundle. Calibration remains approximate.",
                "mask_note": "Valid-lens masks only. Moving/static vehicle masks require subsequent perception and tracking; no masks are falsely labeled as static.",
                "views": views}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (output / "calibration.json").write_text(json.dumps(centered, separators=(",", ":")) + "\n")
    rendered = render_calibration(centered, max(rig["context_ticks"]) / rig["tick_hz"], rig["tick_hz"])
    (output / "render-calibration.json").write_text(json.dumps(rendered, separators=(",", ":")) + "\n")
    for bank in ("single", "multitime"):
        selected_views = [v for v in views if v["bank"] == bank]
        sheet = Image.new("RGB", (6 * 320, (len(selected_views) // 6) * 236), "#18202a")
        draw = ImageDraw.Draw(sheet)
        for i, view in enumerate(selected_views):
            im = Image.open(output / view["image"]["path"]); im.thumbnail((320, 208))
            x, y = (i % 6) * 320, (i // 6) * 236
            sheet.paste(im, (x, y + 24))
            draw.text((x + 4, y + 4), f"{view['camera']}  t={view['sequence_seconds']:.3f}s", fill="white")
        sheet.save(output / f"{bank}-contact.jpg", quality=94)
    return manifest


def self_test():
    rig = {"event": "test", "segment": "test", "width": 640, "height": 416,
           "tick_hz": 8, "context_ticks": [0, 2], "target_ticks": [1], "motion": {}, "cameras": {}}
    K = [[500, 0, 320], [0, 500, 208], [0, 0, 1]]
    for i, name in enumerate(CAMERAS):
        mount = np.eye(4); mount[:3, 3] = [i * .1, i * -.2, 1.4]
        first = mount.copy(); first[:3, 3] += [10, 20, 0]
        later = first.copy(); later[0, 3] += 2
        rig["cameras"][name] = {"K": K, "mount": mount.tolist(), "frames": [
            {"tick": t, "seconds": t / 8, "source_frame": t, "c2w": p.tolist()}
            for t, p in ((0, first), (2, later))]}
    before = copy.deepcopy(rig)
    centered = calibration(rig)
    assert before == rig, "Centering must not mutate source poses"
    means = np.mean([np.array(c["frames"][0]["c2w"])[:3, 3] for c in centered["cameras"].values()], axis=0)
    np.testing.assert_allclose(means, 0, atol=1e-12)
    world = np.array([20., 21., 3.])
    for name in CAMERAS:
        raw = np.array(rig["cameras"][name]["frames"][0]["c2w"])
        shifted = np.array(centered["cameras"][name]["frames"][0]["c2w"])
        np.testing.assert_allclose((world - raw[:3, 3]) @ raw[:3, :3],
            (world - np.array(centered["world_origin"]) - shifted[:3, 3]) @ shifted[:3, :3])
        delta = np.array(centered["cameras"][name]["frames"][1]["c2w"])[:3, 3] - shifted[:3, 3]
        np.testing.assert_allclose(delta, [2, 0, 0])
    virtual = render_calibration(centered, duration=.25, sample_hz=8)
    for name in CAMERAS:
        posed = virtual["cameras"][name]["frames"]
        assert [f["t"] for f in posed] == [0, .125, .25]
        np.testing.assert_allclose(np.array(posed[1]["c2w"])[:3, 3] - np.array(posed[0]["c2w"])[:3, 3], [1, 0, 0])
        assert all("source_frame" not in f and f["virtual"] for f in posed)
    try:
        render_calibration(centered, duration=.5, sample_hz=8)
    except ValueError:
        pass
    else:
        raise AssertionError("Unbounded virtual-camera extrapolation accepted")
    print("Passed common-origin, immutable input, projection-invariance, preserved-motion and bounded synchronized-camera checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?")
    parser.add_argument("sequence", type=Path, nargs="?")
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--sample", type=int, default=96)
    parser.add_argument("--multi-samples", type=int, nargs="+", default=[0, 96, 192])
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--render-calibration", nargs=2, type=Path, metavar=("CALIBRATION", "OUTPUT"))
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.render_calibration:
        source, destination = args.render_calibration
        if destination.exists():
            raise FileExistsError(destination)
        observed = json.loads(source.read_text())
        duration = max(observed["context_ticks"]) / observed["tick_hz"]
        destination.write_text(json.dumps(render_calibration(observed, duration, observed["tick_hz"]), separators=(",", ":")) + "\n")
    elif any(p is None for p in (args.archive, args.sequence, args.output)):
        parser.error("archive, sequence and output are required")
    else:
        result = export(args.archive, args.sequence, args.output, args.sample, args.multi_samples)
        print(json.dumps({"output": str(args.output), "views": len(result["views"]), "world": result["world"]}, indent=2))
