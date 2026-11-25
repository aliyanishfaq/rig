"""Reserve image observations and measure their error after rig refinement."""
import numpy as np


def reserve_observations(model, seed=31):
    random = np.random.default_rng(seed)
    held_out = []
    for point_id, point in list(model.points3D.items()):
        observations = list(point.track.elements)
        if len(observations) < 4:
            continue
        observation = observations[int(random.integers(len(observations)))]
        image = model.images[observation.image_id]
        xy = image.points2D[observation.point2D_idx].xy.copy()
        held_out.append((point_id, observation.image_id, xy))
        model.delete_observation(observation.image_id, observation.point2D_idx)
    return held_out


def evaluate_observations(model, held_out):
    errors = []
    for point_id, image_id, xy in held_out:
        if point_id not in model.points3D or image_id not in model.images:
            continue
        image = model.images[image_id]
        camera_point = image.cam_from_world() * model.points3D[point_id].xyz
        if camera_point[2] <= 0:
            continue
        projected = model.cameras[image.camera_id].img_from_cam(camera_point)
        if projected is not None and np.isfinite(projected).all():
            errors.append(float(np.linalg.norm(projected-xy)))
    return {'reserved_observations':len(held_out), 'valid_observations':len(errors),
        'valid_fraction':len(errors)/max(len(held_out),1),
        'median_pixels':float(np.median(errors)) if errors else None,
        'p90_pixels':float(np.percentile(errors,90)) if errors else None,
        'fraction_within_3_pixels':sum(error<=3 for error in errors)/max(len(held_out),1),
        'scope':'Held out from rig refinement; initial sparse poses and points used these observations.'}
