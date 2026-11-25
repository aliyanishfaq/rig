"""Add half-second camera observations using the existing static reconstruction."""

import argparse
import json
from pathlib import Path

import pycolmap
from calibration_flow import extend_tracks
from calibration_validation import evaluate_observations, reserve_observations
from scipy.spatial.transform import Rotation, Slerp


def midpoint_pose(first, second):
    rotations = Rotation.from_matrix(
        [first.rotation.matrix(), second.rotation.matrix()]
    )
    halfway = Slerp([0, 1], rotations)(0.5)
    center = (first.inverse().translation + second.inverse().translation) / 2
    return pycolmap.Rigid3d(
        pycolmap.Rotation3d(halfway.as_quat()), -halfway.apply(center)
    )


def add_half_steps(model, sequence):
    groups = {}
    for image in model.images.values():
        camera, filename = image.name.split("/")
        groups.setdefault(int(Path(filename).stem), {})[camera] = image
    next_frame = max(model.frames) + 1
    next_image = max(model.images) + 1
    for left, right in zip(sorted(groups), sorted(groups)[1:]):
        if right - left != 2:
            raise ValueError(
                "Expected one source sample between neighboring rig frames"
            )
        first, second = groups[left]["front"].frame, groups[right]["front"].frame
        frame = pycolmap.Frame(frame_id=next_frame, rig_id=first.rig_id)
        frame.rig_from_world = midpoint_pose(
            first.rig_from_world, second.rig_from_world
        )
        added = []
        for camera, ref in groups[left].items():
            name = f"{camera}/{left + 1:06d}.jpg"
            if not (sequence / "images" / name).is_file():
                raise FileNotFoundError(name)
            image = pycolmap.Image(
                image_id=next_image,
                camera_id=ref.camera_id,
                frame_id=next_frame,
                name=name,
            )
            frame.add_data_id(image.data_id)
            added.append(image)
            next_image += 1
        model.add_frame(frame)
        for image in added:
            model.add_image(image)
        model.register_frame(next_frame)
        next_frame += 1


def add_measurements(model, observations):
    existing = {
        (pid, el.image_id): el.point2D_idx
        for pid, point in model.points3D.items()
        for el in point.track.elements
    }
    inserted = adjusted = 0
    for pid, image_id, pixel in observations:
        image = model.images[image_id]
        point_index = existing.get((pid, image_id))
        if point_index is None:
            point_index = len(image.points2D)
            image.points2D.append(pycolmap.Point2D(xy=pixel))
            model.add_observation(pid, pycolmap.TrackElement(image_id, point_index))
            inserted += 1
        else:
            image.points2D[point_index].xy = pixel
            adjusted += 1
    return inserted, adjusted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("--name", default="rig-flow-halfsteps")
    args = parser.parse_args()
    if Path(args.name).name != args.name or args.name in (".", ".."):
        raise ValueError("Expected an output directory name")
    previous = args.sequence / "rig-opencv"
    output = args.sequence / args.name
    output.mkdir(exist_ok=False)
    original = json.loads((previous / "report.json").read_text())
    model = pycolmap.Reconstruction(previous / "model")
    held = reserve_observations(pycolmap.Reconstruction(previous / "cropped"))
    add_half_steps(model, args.sequence)
    tracks = list(extend_tracks(args.sequence, model, held, consensus=True))
    added, adjusted = add_measurements(model, tracks)
    settings = pycolmap.BundleAdjustmentOptions()
    settings.loss_function_type = pycolmap.LossFunctionType.SOFT_L1
    settings.solver_options.num_threads = 4
    settings.solver_options.max_num_iterations = 90
    for _ in range(2):
        pycolmap.bundle_adjustment(model, settings)
        pycolmap.ObservationManager(model).filter_all_points3D(4, 1.5)
    model.update_point_3d_errors()
    scores = evaluate_observations(model, held)
    retained = model.num_points3D() / original["initial_points"]
    passed = (
        scores["reserved_observations"] >= 200
        and scores["fraction_within_3_pixels"] >= 0.8
        and retained >= 0.6
    )
    report = {
        "status": "passes_refinement_check" if passed else "rejected_refinement_check",
        "initial_points": original["initial_points"],
        "retained_fraction": retained,
        "retained_points": model.num_points3D(),
        "after_holdout": scores,
        "window_seconds": original["window_seconds"],
        "added_training_observations": added,
        "refined_training_observations": adjusted,
        "camera_images": model.num_reg_images(),
        "metric_scale": False,
    }
    (output / "model").mkdir()
    model.write(output / "model")
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
