"""Render assets for persistent, footage-colored traffic in the viewer."""

from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np

from .carving import carve_surface
from .photo_patch import make_photo_patch
from .surfaces import make_surface, shape_score
from .trajectory import fit_trajectory, held_contact_errors
from .turning import fit_turning_pose, yaw_rotation


def bbox_iou(projected, observed):
    intersection = np.maximum(
        0, np.minimum(projected[2:], observed[2:]) - np.maximum(projected[:2], observed[:2])
    )
    area = np.prod(intersection)
    total = np.prod(projected[2:] - projected[:2]) + np.prod(observed[2:] - observed[:2]) - area
    return float(area / max(total, 1e-6))


def silhouette_agreement(scene, points, samples, observations):
    poses = {
        sample["t"]: (np.array(sample["position"]), sample.get("yaw", 0)) for sample in samples
    }
    offsets = points[:: max(1, len(points) // 300), :3]
    scores = []
    for observation in observations[:: max(1, len(observations) // 32)]:
        if observation.time not in poses:
            continue
        lens, rotation, center = scene.camera_pose(observation.camera, observation.time)
        position, yaw = poses[observation.time]
        xyz = position + offsets @ yaw_rotation(yaw).T - center
        camera_points = np.einsum("ji,nj->ni", rotation, xyz)
        camera_points = camera_points[camera_points[:, 2] > 0.01]
        if len(camera_points) < 3:
            scores.append(0.0)
            continue
        projected = (
            lens.img_from_cam(camera_points)
            * np.asarray(observation.size)
            / [lens.width, lens.height]
            - 0.5
        )
        projected = np.clip(projected, [0, 0], observation.size)
        bounds = np.r_[np.min(projected, axis=0), np.max(projected, axis=0)]
        scores.append(bbox_iou(bounds, observation.bbox))
    return scores


def write_track(index, group, sources, scene, height, depth, directory, road_normal):
    observations = sorted(
        (sample for key in group for sample in sources[key]), key=lambda s: s.time
    )
    if len({s.camera for s in observations}) == 1:
        # Without a second view, an image border can replace the car edge and bias
        # the ground contact toward the visible fragment.
        observations = [s for s in observations if s.bbox[0] > 3 and s.bbox[2] < s.size[0] - 3]
        if len(observations) < 5:
            return None, "insufficient complete silhouettes", None
    samples, residuals = fit_trajectory(observations, height)
    if len(samples) < 5:
        return None, "short trajectory", None
    observed_times = {s["t"] for s in samples}
    available = [s for s in observations if s.time in observed_times]
    ranked = sorted(
        available, key=lambda s: shape_score(s, (s.camera, s.time) in depth), reverse=True
    )
    # Try distinct actual views when a heavily occluded template disagrees with later views.
    references = [ranked[0]]
    for option in ranked[1:]:
        if len(references) >= 4:
            break
        if all(r.camera != option.camera or abs(r.time - option.time) >= 1.5 for r in references):
            references.append(option)
    best = None
    for ref in references:
        vertices, triangles, representation = make_surface(
            ref, scene, depth.get((ref.camera, ref.time))
        )
        if not len(triangles):
            continue
        agreement = silhouette_agreement(scene, vertices, samples, observations)
        if not agreement:
            continue
        score = float(np.median(agreement))
        if best is None or score > best[0]:
            best = (score, ref, vertices, triangles, representation, agreement)
        if score >= 0.7:
            break
    if best is None or best[0] < 0.25:
        return None, "poor projected silhouette agreement", None
    score, ref, vertices, triangles, representation, agreement = best
    turn = fit_turning_pose(scene, samples, observations, road_normal, height)
    hull = None
    pose_fit = None
    if turn is not None:
        turning_samples, pose_fit = turn
        hull = carve_surface(
            observations,
            turning_samples,
            scene,
            height,
            pose_fit["proxy_dimensions_camera_heights"],
        )
        if (
            hull is not None
            and np.median(silhouette_agreement(scene, hull[0], turning_samples, observations))
            >= 0.5
        ):
            samples = turning_samples
        else:
            hull = None
            pose_fit = None
    if hull is None:
        hull = carve_surface(observations, samples, scene, height)
    carving = None
    if hull is not None:
        hull_vertices, hull_faces, carving = hull
        hull_agreement = silhouette_agreement(scene, hull_vertices, samples, observations)
        if hull_agreement and np.median(hull_agreement) >= 0.5:
            vertices, triangles = hull_vertices, hull_faces
            agreement = hull_agreement
            score = float(np.median(agreement))
            representation = "silhouette visual hull"
        else:
            carving = None
    name = f"vehicle-{index:03d}"
    patch = None
    if pose_fit:
        patch = make_photo_patch(vertices, triangles, observations, samples, scene, directory, name)
        if patch is not None:
            # The overlay carries measured appearance. Keep the uncovered side
            # neutral, including areas with an ill-conditioned source projection.
            vertices[:, 3:] = 0.02624
    digest = sha256(vertices.tobytes())
    digest.update(triangles.tobytes())
    shape_name = name + "-" + digest.hexdigest()[:12]
    vertices.tofile(directory / (shape_name + ".bin"))
    triangles.tofile(directory / (shape_name + ".indices.bin"))
    track = {
        "id": name,
        "class_name": Counter(s.label for s in observations).most_common(1)[0][0],
        "source_tracks": list(group),
        "cameras": sorted({s.camera for s in observations}),
        "samples": samples,
        "shape": f"tracks/shapes/{shape_name}.bin",
        "point_count": len(vertices),
        "triangles": f"tracks/shapes/{shape_name}.indices.bin",
        "index_count": triangles.size,
        "representation": representation,
        "reference": {
            "camera": ref.camera,
            "t": ref.time,
            "source": str(Path(ref.camera) / ref.image.name),
            "confidence": ref.confidence,
        },
        "median_bbox_iou": score,
        "carving_check": carving,
        "heading_fit": pose_fit,
    }
    if patch is not None:
        track["preferred_view"] = patch.pop("preferred_view")
        track["texture_patch"] = patch
        carving.pop("unobserved_color_vertex_fraction", None)
    return (
        track,
        None,
        {
            "reprojection_ious": agreement,
            "held_contact_errors": held_contact_errors(observations, height),
            "smoothing_displacement_camera_heights": residuals,
        },
    )
