"""Test a frozen rig on a second drive using front-only visual odometry and Tesla speed."""

import argparse
import json
import shutil
from pathlib import Path

import pycolmap
from calibration_epipolar import epipolar_errors, summary
from calibration_scale import estimate


def front_odometry_settings(names):
    settings = pycolmap.IncrementalPipelineOptions()
    settings.image_names = names
    settings.num_threads = 4
    settings.min_model_size = 4
    settings.ba_refine_focal_length = False
    settings.ba_refine_extra_params = False
    settings.ba_refine_principal_point = False
    settings.mapper.init_min_num_inliers = 40
    settings.mapper.init_min_tri_angle = 4
    return settings


def fit_front_only(sequence, output, base):
    copied = output / "database.db"
    existing = sequence / "geometry-probe" / "database.db"
    if existing.is_file():
        shutil.copy2(existing, copied)
    else:
        camera = base["front"].camera
        clips = json.loads((sequence / "sequence.json").read_text())["cameras"]["front"]
        names = [
            str(Path(sample["image"]).relative_to("images"))
            for sample in clips["samples"]
        ]
        if any(not (sequence / "masks" / (name + ".png")).is_file() for name in names):
            raise ValueError("Missing front static feature mask")
        pycolmap.extract_features(
            str(copied),
            str(sequence / "images"),
            image_names=names,
            camera_mode=pycolmap.CameraMode.SINGLE,
            camera_model="OPENCV",
            reader_options={
                "mask_path": str(sequence / "masks"),
                "camera_params": ",".join(str(x) for x in camera.params),
            },
            sift_options={
                "max_num_features": 8192,
                "max_image_size": 1448,
                "num_threads": 4,
                "use_gpu": False,
            },
            device=pycolmap.Device.cpu,
        )
        pycolmap.match_exhaustive(
            str(copied),
            sift_options={"num_threads": 4, "use_gpu": False},
            device=pycolmap.Device.cpu,
        )
    db = pycolmap.Database(str(copied))
    images = db.read_all_images()
    front = [i for i in images if i.name.startswith("front/")]
    camera = base["front"].camera
    db.update_camera(
        pycolmap.Camera(
            model=camera.model,
            width=camera.width,
            height=camera.height,
            params=camera.params,
            camera_id=front[0].camera_id,
        )
    )
    db.close()
    settings = front_odometry_settings([im.name for im in front])
    (output / "front-odometry").mkdir()
    return pycolmap.incremental_mapping(
        str(copied),
        str(sequence / "images"),
        str(output / "front-odometry"),
        options=settings,
    )


def test_transfer(sequence, output, frozen_rig, models, model_scale):
    report = []
    db = pycolmap.Database(str(output / "database.db"))
    registered = {i.name: i for i in db.read_all_images()}
    metadata = json.loads((sequence / "sequence.json").read_text())
    for component, model in models.items():
        images = {Path(im.name).stem: im for im in model.images.values()}
        if len(images) < 5:
            report.append(
                {
                    "component": component,
                    "front_poses": len(images),
                    "status": "insufficient_intervals_for_scale",
                }
            )
            continue
        scale = estimate(metadata, model)
        groups = {}
        counts = {}
        for target in ("left_pillar", "right_pillar"):
            if target not in metadata["cameras"]:
                continue
            errors = []
            eligible = 0
            frozen = (
                frozen_rig[target].cam_from_world()
                * frozen_rig["front"].cam_from_world().inverse()
            )
            relative = pycolmap.Rigid3d(
                frozen.rotation,
                frozen.translation * model_scale / scale["meters_per_model_unit"],
            )
            for stem, source in images.items():
                for target_stem, ego in images.items():
                    delay = (int(target_stem) - int(stem)) / metadata["sample_rate"]
                    if not 0 < delay <= 4:
                        continue
                    target_image = registered.get(f"{target}/{target_stem}.jpg")
                    if not target_image or not db.exists_matches(
                        source.image_id, target_image.image_id
                    ):
                        continue
                    matches = db.read_matches(source.image_id, target_image.image_id)
                    if not len(matches):
                        continue
                    eligible += 1
                    pose = (
                        relative
                        * ego.cam_from_world()
                        * source.cam_from_world().inverse()
                    )
                    xy0 = db.read_keypoints(source.image_id)[matches[:, 0], :2].astype(
                        float
                    )
                    xy1 = db.read_keypoints(target_image.image_id)[
                        matches[:, 1], :2
                    ].astype(float)
                    errors.append(
                        epipolar_errors(
                            frozen_rig["front"].camera,
                            frozen_rig[target].camera,
                            pose,
                            xy0,
                            xy1,
                        )
                    )
            counts[target] = eligible
            if errors:
                groups[target] = summary(errors)
        report.append(
            {
                "component": component,
                "front_poses": len(images),
                "eligible_pairs": counts,
                "results": groups,
                "scale_check": scale["alternating_interval_check"],
            }
        )
    db.close()
    return report


def write_schedule(sequence, output, models):
    from itertools import combinations

    metadata = json.loads((sequence / "sequence.json").read_text())
    targets = sorted(set(metadata["cameras"]) & {"left_pillar", "right_pillar"})
    pairs = set()
    for model in models:
        stems = sorted(int(Path(im.name).stem) for im in model.images.values())
        for left, right in combinations(stems, 2):
            if not 0 < (right - left) / metadata["sample_rate"] <= 4:
                continue
            a = f"front/{left:06d}.jpg"
            for target in ["front"] + targets:
                b = f"{target}/{right:06d}.jpg"
                pairs.add((f"{left:06d}-{target}-{right:06d}", a, b))
    (output / "turn-schedule.json").write_text(
        json.dumps(sorted(pairs), indent=2) + "\n"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    output = args.sequence / "front-turn-transfer"
    output.mkdir(exist_ok=False)
    model = pycolmap.Reconstruction(args.source / "rig-opencv" / "model")
    frame = next(iter(model.frames))
    frozen = {
        im.name.split("/")[0]: im
        for im in model.images.values()
        if im.frame_id == frame
    }
    meters = json.loads((args.source / "rig-opencv-telemetry-scale.json").read_text())[
        "meters_per_model_unit"
    ]
    models = fit_front_only(args.sequence, output, frozen)
    write_schedule(args.sequence, output, models.values())
    result = test_transfer(args.sequence, output, frozen, models, meters)
    report = {
        "components": result,
        "scope": "Frozen six-camera rig from another segment, front-only SIFT odometry, integrated Tesla speed for scale. All raw stored front-to-later-pillar SIFT candidate matches over lags of one to four seconds within recovered odometry components.",
    }
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
