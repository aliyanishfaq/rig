"""Measured traffic from this job's calibrated exposures; no stored scene tracks.

Positions use a local flat-road prior and image-fitted complete class meshes.
Ambiguous and inconsistent tracks are explicitly reported, never extrapolated
into an invented drive. A bounded silhouette fallback can recover prominent
side-clipped moving cars. Actual exposure times are kept throughout.
"""

from pathlib import Path
import json
import time
import math
from collections import defaultdict
import numpy as np
import cv2
from rig_pipeline.processing.appearance import body_paint_pixels, apply_vehicle_materials


def geometry(request):
    import pycolmap
    from concurrent.futures import ThreadPoolExecutor
    from rig_pipeline.reconstruction.cross_clip.prepare import load_lenses
    from rig_pipeline.reconstruction.drive_replay.geometry import Motion, mounting_poses
    from rig_pipeline.reconstruction.drive_replay.stationary import StationaryMotion
    from rig_pipeline.reconstruction.drive_replay.prepare import camera_frames
    from rig_pipeline.reconstruction.telemetry_timing import MissingTelemetryError
    from worker import save, cached, receipt, fresh

    start = time.monotonic()
    work = Path(request["work"])
    cfg = request["configuration"]
    stage = work / "traffic-geometry-stage.json"
    if cached(stage, request["fingerprint"]):
        return
    prepared = Path(request["prepared_manifest"])
    data = json.loads(prepared.read_text())
    sequence = prepared.parent / "sequence"
    meta = json.loads((sequence / "sequence.json").read_text())
    ticks = list(range(0, round(data["duration_seconds"] * 8) + 1, 4))
    try:
        motion = Motion(meta)
    except MissingTelemetryError:
        motion = StationaryMotion(meta, sequence, ticks)
    reconstruction = pycolmap.Reconstruction(cfg["lenses"])
    lenses = load_lenses(reconstruction)
    mounts = mounting_poses(Path(cfg["mounts"]))
    dest = work / "traffic-observations"
    fresh(dest)
    plan = {"context_ticks": ticks, "target_ticks": []}
    with ThreadPoolExecutor(3) as pool:
        cameras = dict(
            f.result()
            for f in [
                pool.submit(camera_frames, c, meta["cameras"][c], lenses[c], mounts[c], motion, plan, sequence, dest)
                for c in meta["cameras"]
            ]
        )
    origin = np.asarray(data["world_origin"])
    views = []
    for name, camera in cameras.items():
        for frame in camera["frames"]:
            pose = np.asarray(frame["c2w"])
            pose[:3, 3] -= origin
            path = dest / "inputs" / name / f"{frame['tick']:03}.jpg"
            views.append(
                {
                    "id": f"{name}-{frame['tick']:03}",
                    "camera": name,
                    "tick": frame["tick"],
                    "time": frame["seconds"],
                    "source_frame_index": frame["source_frame"],
                    "image": str(path),
                    "K": camera["K"],
                    "c2w": pose.tolist(),
                }
            )
    save(
        dest / "observations.json",
        {
            "views": views,
            "sample_hz": 2,
            "world_origin": origin.tolist(),
            "input_sha256": data["input_sha256"],
            "time_basis": "actual source PTS plus calibrated camera clock offset",
        },
    )
    receipt(stage, request["fingerprint"], [p for p in dest.rglob("*") if p.is_file()], start, observations=len(views))


def ground_contact(item, K, c2w, ground_z, width=640, height=416):
    """A measured lower silhouette contact; reject missing ground or horizon rays."""
    poly = np.asarray(item["polygon"], np.int32)
    mask = np.zeros((height, width), np.uint8)
    cv2.fillPoly(mask, [poly], 1)
    y, x = np.nonzero(mask)
    if len(x) < 180 or np.ptp(y) < 18 or np.ptp(x) < 18 or y.max() >= height - 4 or x.min() < 4 or x.max() >= width - 4:
        return None
    band = y >= np.quantile(y, 0.96)
    uv = np.array([np.median(x[band]), np.quantile(y, 0.99), 1.0])
    ray = c2w[:3, :3] @ np.linalg.solve(K, uv)
    if ray[2] >= -0.018:
        return None
    scale = (ground_z - c2w[2, 3]) / ray[2]
    if not 1.5 < scale < 55:
        return None
    point = c2w[:3, 3] + scale * ray
    if not np.isfinite(point).all():
        return None
    return point


def corners(center, yaw, dimensions):
    l, w, h = dimensions
    xyz = np.array([[x * l / 2, y * w / 2, z * h] for x in [-1, 1] for y in [-1, 1] for z in [0, 1]])
    c, s = np.cos(yaw), np.sin(yaw)
    r = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    return xyz @ r.T + center


def projected_box(center, yaw, dimensions, K, c2w):
    xyz = (corners(center, yaw, dimensions) - c2w[:3, 3]) @ c2w[:3, :3]
    if np.any(xyz[:, 2] < 0.2):
        return None
    uv = xyz @ K.T
    uv = uv[:, :2] / uv[:, 2:]
    return np.r_[uv.min(0), uv.max(0)]


def robust_velocity(times, positions):
    """Median pair slopes reject isolated range noise without assuming a road yaw."""
    slopes = [
        (positions[j, :2] - positions[i, :2]) / (times[j] - times[i])
        for i in range(len(times))
        for j in range(i + 1, len(times))
        if times[j] - times[i] >= 1
    ]
    return np.median(slopes, axis=0) if slopes else np.zeros(2)


def motion_headings(velocity, fallback_yaw, window, minimum_speed=0.7):
    """Unwrap reliable directions before holding/smoothing stopped intervals.

    Low-speed range jitter has no heading evidence. Including it in unwrap can
    accumulate full turns; replacing those samples with a zero-branch heading
    afterward makes scalar smoothing rotate a straight-moving car through 2pi.
    """
    from scipy.signal import savgol_filter

    velocity = np.asarray(velocity, dtype=float)
    if velocity.ndim != 2 or velocity.shape[1] != 2 or not np.isfinite(velocity).all():
        raise ValueError("Finite planar velocities required")
    if not np.isfinite(fallback_yaw) or minimum_speed <= 0:
        raise ValueError("Finite fallback heading and positive speed threshold required")
    valid = np.flatnonzero(np.linalg.norm(velocity, axis=1) > minimum_speed)
    if not len(valid):
        angles = np.full(len(velocity), fallback_yaw, dtype=float)
    else:
        direction = np.unwrap(np.arctan2(velocity[valid, 1], velocity[valid, 0]))
        previous = np.clip(np.searchsorted(valid, np.arange(len(velocity)), side="right") - 1, 0, len(valid) - 1)
        angles = direction[previous]
    return savgol_filter(angles, window, 2) if window >= 5 else angles


def fit_track(items, ground_z):
    from scipy.optimize import least_squares
    from scipy.signal import savgol_filter

    def box_iou(a, b):
        overlap = np.maximum(np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2]), 0)
        intersection = float(np.prod(overlap))
        return intersection / max(1.0, float(np.prod(a[2:] - a[:2]) + np.prod(b[2:] - b[:2]) - intersection))

    items = sorted(items, key=lambda o: o["time"])
    t = np.array([o["time"] for o in items])
    points = np.array([o["contact"] for o in items])
    if len(items) < 5 or t[-1] - t[0] < 2:
        return None, "fewer than five ground-supported observations spanning two seconds"
    if np.any(np.diff(t) > 0.76):
        return None, "observation gap exceeds supported interpolation"
    v = robust_velocity(t, points)
    speed = np.linalg.norm(v)
    if speed < 0.8 or speed > 40:
        return None, "motion heading not reliably supported (stationary or implausible speed)"
    yaw = float(np.arctan2(v[1], v[0]))
    classes = [o["class_name"] for o in items]
    shapes = [("sedan", [4.6, 1.82, 1.48]), ("suv", [4.75, 1.9, 1.78])]
    body_prior = items[0].get("body_prior")
    dimensions = {
        "sedan": [4.6, 1.82, 1.48],
        "suv": [4.75, 1.9, 1.78],
        "pickup": [5.3, 2.0, 1.82],
        "hatchback": [4.2, 1.75, 1.48],
        "minivan": [5.1, 1.98, 1.85],
        "van": [6.3, 2.1, 2.7],
    }
    if body_prior:
        if body_prior["kind"] not in dimensions:
            return (
                None,
                "articulated/heavy vehicle requires whole-vehicle registration; cab fragments are not a full traffic asset",
            )
        shapes = [(body_prior["kind"], dimensions[body_prior["kind"]])]
    if classes.count("truck") + classes.count("bus") > len(classes) / 2:
        if not body_prior or body_prior["kind"] != "van":
            return None, "heavy vehicle identity/extent unsupported by this fast rigid-car fitter"
    best = None
    for kind, dim in shapes:
        fitted = []
        ious = []
        residuals = []
        for obs in items:
            pose = np.asarray(obs["c2w"])
            K = np.asarray(obs["K"])
            box = np.asarray(obs["bbox"])
            scale = np.maximum(box[2:] - box[:2], 12)
            contact = np.asarray(obs["contact"])
            direction = contact[:2] - pose[:2, 3]
            direction /= max(np.linalg.norm(direction), 1e-8)
            start = contact[:2] + direction * dim[1] / 2

            def residual(xy):
                predicted = projected_box([*xy, ground_z], yaw, dim, K, pose)
                if predicted is None:
                    return np.full(6, 100.0)
                error = (predicted - box) / np.tile(scale, 2)
                # Censored edges impose one-sided constraints, not fake edges.
                for k, edge in enumerate([0, 0, 639, 415]):
                    if k < 2 and box[k] < 3:
                        error[k] = max(0, error[k])
                    if k >= 2 and box[k] > edge - 3:
                        error[k] = min(0, error[k])
                return np.r_[error, (xy - start) * 0.025]

            fit = least_squares(
                residual, start, bounds=(start - 8, start + 8), loss="soft_l1", f_scale=0.2, max_nfev=45
            )
            center = np.r_[fit.x, ground_z]
            predicted = projected_box(center, yaw, dim, K, pose)
            fitted.append(center)
            ious.append(
                box_iou(np.clip(predicted, [0, 0, 0, 0], [639, 415, 639, 415]), box) if predicted is not None else 0.0
            )
            residuals.append(float(np.linalg.norm(fit.fun[:4])))
        fitted = np.array(fitted)
        v2 = robust_velocity(t, fitted)
        speed2 = np.linalg.norm(v2)
        # A class is a prior, not a claim that make/model or exact dimensions were observed.
        score = float(np.median(ious)) - 0.02 * math.log(dim[0] / 4.6) ** 2
        if best is None or score > best[0]:
            best = (score, kind, dim, fitted, ious, residuals, v2, speed2)
    _, kind, dim, p, ious, residuals, v, speed = best
    if np.median(ious) < 0.45:
        return None, "image-fitted vehicle box overlap below 0.45"
    if not 0.8 < speed < 40:
        return None, "fitted displacement does not support reliable moving heading"
    local_speed = np.linalg.norm(np.diff(p[:, :2], axis=0), axis=1) / np.diff(t)
    if np.quantile(local_speed, 0.9) > max(30, 3 * speed):
        return None, "range jitter makes trajectory unreliable"
    window = min(7, len(p) if len(p) % 2 else len(p) - 1)
    smooth = savgol_filter(p, window, 2, axis=0) if window >= 5 else p
    residual = np.linalg.norm(smooth[:, :2] - p[:, :2], axis=1)
    if np.median(residual) > 1.5:
        return None, "trajectory smoothing correction exceeds 1.5m"
    displacement = float(np.linalg.norm(smooth[-1, :2] - smooth[0, :2]))
    if displacement < max(2.5, 4 * float(np.median(residual))):
        return None, "net motion is not sufficiently larger than localization noise"
    # Local motion determines heading on turns; no manual front/rear flip.
    velocity = np.gradient(smooth[:, :2], t, axis=0)
    yaw = float(np.arctan2(v[1], v[0]))
    angles = motion_headings(velocity, yaw, window)
    final_ious = []
    for obs, center, angle in zip(items, smooth, angles):
        box = projected_box(center, angle, dim, np.asarray(obs["K"]), np.asarray(obs["c2w"]))
        final_ious.append(
            box_iou(np.clip(box, [0, 0, 0, 0], [639, 415, 639, 415]), np.asarray(obs["bbox"]))
            if box is not None
            else 0.0
        )
    if np.median(final_ious) < 0.4:
        return None, "smoothed trajectory and measured heading do not retain source image alignment"
    if np.quantile(final_ious, 0.1) < 0.25:
        return None, "part of trajectory is not aligned to visible vehicle evidence"

    # A parked object can acquire spurious world velocity from range error.
    # Compare an independently fitted static pose against the same images.
    def static_residual(params):
        result = []
        for obs in items:
            box = projected_box(
                [params[0], params[1], ground_z], params[2], dim, np.asarray(obs["K"]), np.asarray(obs["c2w"])
            )
            actual = np.asarray(obs["bbox"])
            scale = np.maximum(actual[2:] - actual[:2], 12)
            result.extend(((box - actual) / np.tile(scale, 2)).tolist() if box is not None else [10] * 4)
        return result

    static = least_squares(
        static_residual, [*np.median(smooth[:, :2], axis=0), yaw], loss="soft_l1", f_scale=0.2, max_nfev=50
    )
    static_ious = []
    for obs in items:
        box = projected_box([*static.x[:2], ground_z], static.x[2], dim, np.asarray(obs["K"]), np.asarray(obs["c2w"]))
        static_ious.append(box_iou(box, np.asarray(obs["bbox"])) if box is not None else 0.0)
    if np.median(final_ious) - np.median(static_ious) < 0.15:
        return None, "static pose explains observations; moving trajectory not established"
    return {
        "kind": kind,
        "dimensions": dim,
        "samples": [
            {"t": float(ti), "position": point.tolist(), "yaw": float(a)} for ti, point, a in zip(t, smooth, angles)
        ],
        "median_box_iou": float(np.median(final_ious)),
        "median_smoothing_m": float(np.median(residual)),
        "static_alternative_median_iou": float(np.median(static_ious)),
        "speed_mps": float(speed),
        "observation_count": len(items),
        "source_observations": items,
    }, None


def appearance_color(items):
    colors = []
    for item in sorted(
        items, key=lambda i: (i["bbox"][2] - i["bbox"][0]) * (i["bbox"][3] - i["bbox"][1]), reverse=True
    )[:5]:
        rgb = cv2.cvtColor(cv2.imread(item["image"]), cv2.COLOR_BGR2RGB)
        mask = np.zeros(rgb.shape[:2], np.uint8)
        cv2.fillPoly(mask, [np.asarray(item["polygon"], np.int32)], 1)
        x0, y0, x1, y1 = item["bbox"]
        values = body_paint_pixels(rgb, mask, item["bbox"])
        if len(values) > 20:
            colors.append(np.median(values, axis=0))
    color = np.median(colors, axis=0) if colors else np.array([80, 80, 80])
    # Limited exposure compensation for a mesh shaded again by scene lighting.
    color = np.clip(color * 1.35, 25, 220)
    return [int(v) for v in color]


def mesh_asset(kind, dimensions, color, output, library=None):
    import trimesh
    from rig_pipeline.reconstruction.generative_street.vehicle_mesh import loft, plate, material, build_semi

    l, w, h = dimensions
    names = {
        "sedan": ("family-sedan", 1.82),
        "suv": ("suv", 1.88),
        "van": ("delivery-van", 2.1),
        "pickup": ("pickup-truck", 2.0),
        "hatchback": ("hatchback", 1.75),
        "minivan": ("family-minivan", 1.98),
    }
    if library is not None and kind in names:
        name, body_width = names[kind]
        source = Path(library) / (name + "-normalized.glb")
        scene = trimesh.load(source, force="scene")
        bounds = scene.bounds
        extent = bounds[1] - bounds[0]
        transform = np.eye(4)
        transform[:3, :3] = np.diag([l / extent[0], w / body_width, h / extent[2]])
        scene.apply_transform(transform)
        for mesh in scene.geometry.values():
            mat = mesh.visual.material
            if (mat.name or "").lower() in ["paint", "paint_body"]:
                mat.baseColorFactor = color + [255]
                mat.baseColorTexture = None
        scene.export(output)
        apply_vehicle_materials(output, color)
        return
    if kind == "semi":
        scene = build_semi(l, w, h, False)
        scene.export(output)
        return
    scene = trimesh.Scene()
    paint = material("Body color fitted to observed pixels", color + [255], 0.25, 0.36)
    dark = material("Tire rubber", [18, 19, 20, 255], 0, 0.9)
    glass = material("Opaque tinted glazing", [25, 38, 43, 255], 0.35, 0.18)
    silver = material("Wheel alloy", [100, 110, 115, 255], 0.7, 0.3)
    red = material("Rear lights", [180, 8, 8, 255], 0, 0.3, [0.55, 0.01, 0.005])
    white = material("Headlights", [210, 217, 216, 255], 0, 0.3, [0.3, 0.32, 0.35])

    def add(name, mesh, mat):
        mesh.visual = trimesh.visual.TextureVisuals(material=mat)
        scene.add_geometry(mesh, node_name=name, geom_name=name)

    def box(name, xyz, size, mat):
        m = trimesh.creation.box(extents=size)
        m.apply_translation(xyz)
        add(name, m, mat)

    radius = min(0.34, h * 0.22)
    low = radius * 0.55
    if kind in ["van", "truck"]:
        box("Closed cargo body", [-l * 0.1, 0, h * 0.53], [l * 0.72, w, h * 0.86], paint)
        box("Closed driving cab", [l * 0.36, 0, h * 0.35], [l * 0.25, w * 0.96, h * 0.57], paint)
        box("Windshield", [l * 0.487, 0, h * 0.49], [0.02, w * 0.78, h * 0.20], glass)
    else:
        sections = [
            (-l * 0.5, w * 0.37, low, h * 0.47, 0.09),
            (-l * 0.38, w * 0.5, low, h * 0.55, 0.13),
            (l * 0.32, w * 0.5, low, h * 0.55, 0.13),
            (l * 0.5, w * 0.40, low, h * 0.43, 0.10),
        ]
        add("Closed sculpted body", loft(sections), paint)
        rear = -l * 0.30 if kind == "suv" else -l * 0.23
        add(
            "Closed roof and cabin",
            loft(
                [
                    (rear, w * 0.44, h * 0.48, h * 0.91, 0.09),
                    (rear + l * 0.10, w * 0.42, h * 0.48, h, 0.12),
                    (l * 0.13, w * 0.41, h * 0.48, h, 0.12),
                    (l * 0.31, w * 0.44, h * 0.48, h * 0.58, 0.08),
                ]
            ),
            paint,
        )
        for side in [-1, 1]:
            add(
                "Side glazing " + str(side),
                plate(
                    [
                        [rear + 0.05, side * w * 0.444, h * 0.59],
                        [l * 0.25, side * w * 0.444, h * 0.59],
                        [l * 0.11, side * w * 0.416, h * 0.92],
                        [rear + l * 0.12, side * w * 0.426, h * 0.92],
                    ]
                ),
                glass,
            )
        add(
            "Windshield",
            plate(
                [
                    [l * 0.29, -w * 0.39, h * 0.61],
                    [l * 0.29, w * 0.39, h * 0.61],
                    [l * 0.13, w * 0.37, h * 0.93],
                    [l * 0.13, -w * 0.37, h * 0.93],
                ]
            ),
            glass,
        )
        add(
            "Rear glazing",
            plate(
                [
                    [rear - 0.01, -w * 0.37, h * 0.61],
                    [rear - 0.01, w * 0.37, h * 0.61],
                    [rear + l * 0.09, w * 0.37, h * 0.91],
                    [rear + l * 0.09, -w * 0.37, h * 0.91],
                ]
            ),
            glass,
        )
    for x in [-l * 0.32, l * 0.32]:
        for side in [-1, 1]:
            for label, r, depth, mat in [("Tire", radius, 0.23, dark), ("Rim", radius * 0.63, 0.245, silver)]:
                m = trimesh.creation.cylinder(r, depth, sections=24)
                m.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))
                m.apply_translation([x, side * (w * 0.49), radius])
                add(f"{label}{x}{side}", m, mat)
    for side in [-1, 1]:
        box("Rear light" + str(side), [-l * 0.502, side * w * 0.32, h * 0.43], [0.03, w * 0.18, h * 0.08], red)
        box("Front light" + str(side), [l * 0.502, side * w * 0.32, h * 0.43], [0.03, w * 0.18, h * 0.08], white)
    scene.export(output)
    apply_vehicle_materials(output, color)


def _prefetch_vehicle_detections(views, start, cache, detector, checkpoint, batch_size=4):
    """Checkpoint a bounded batch of missing views without changing tracker order.

    A resumed cache may contain arbitrary gaps. Select and map each prediction
    by its source view, rather than treating cached views as detector inputs.
    Decode the whole batch before publishing it so a failed batch is retriable.
    """
    from PIL import Image
    from torchvision.transforms.functional import to_tensor
    from rig_pipeline.reconstruction.drive_replay.perception import vehicle_instances

    if batch_size < 1:
        raise ValueError("Detection batch size must be positive")
    pending = []
    for view in views[start:]:
        if view["id"] not in cache:
            pending.append(view)
            if len(pending) == batch_size:
                break
    if not pending:
        return
    inputs = []
    for view in pending:
        with Image.open(view["image"]) as image:
            inputs.append(to_tensor(image.convert("RGB")))
    predictions = detector(inputs)
    if len(predictions) != len(pending):
        raise ValueError("Detector returned a different number of predictions than source views")
    decoded = [vehicle_instances(prediction) for prediction in predictions]
    cache.update((view["id"], detections) for view, detections in zip(pending, decoded))
    checkpoint()


def run(request):
    import torch
    from PIL import Image
    from rig_pipeline.reconstruction.drive_replay.perception import vehicle_model
    from rig_pipeline.reconstruction.car_association import CameraTracker
    from worker import save, cached, receipt, digest, fresh

    start = time.monotonic()
    work = Path(request["work"])
    stage = work / "traffic-stage.json"
    if cached(stage, request["fingerprint"]):
        return
    data = json.loads(Path(request["prepared_manifest"]).read_text())
    observations = json.loads((work / "traffic-observations/observations.json").read_text())
    ego = json.loads(Path(data["ego_actor_path"]).read_text())
    ground_z = float(np.median([s["position"][2] for s in ego["samples"]]))
    torch.set_num_threads(4)
    cv2.setNumThreads(1)
    detector = vehicle_model("cpu")
    dest = work / "traffic"
    fresh(dest)
    tracks = defaultdict(list)
    rejected_detections = []
    inventory = []
    detection_path = work / "traffic-detections.json"
    detector_fingerprint = (
        digest(work / "traffic-observations/observations.json") + "-maskrcnn-resnet50-fpn-v2-coco-v1-default-480-840-v1"
    )
    detection_cache = {}
    if detection_path.exists():
        checkpoint = json.loads(detection_path.read_text())
        if checkpoint["fingerprint"] == detector_fingerprint:
            detection_cache = checkpoint["views"]

    def checkpoint_detections():
        save(detection_path, {"fingerprint": detector_fingerprint, "views": detection_cache})

    trackers = {}
    indices = defaultdict(int)
    with torch.inference_mode():
        for n, view in enumerate(observations["views"]):
            image = Image.open(view["image"]).convert("RGB")
            if view["id"] not in detection_cache:
                _prefetch_vehicle_detections(observations["views"], n, detection_cache, detector, checkpoint_detections)
            detections = detection_cache[view["id"]]
            camera = view["camera"]
            tracker = trackers.setdefault(camera, CameraTracker(camera))
            linked = tracker.step(indices[camera], cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR), detections)
            indices[camera] += 1
            inventory.append({"view": view["id"], "time": view["time"], "detections": linked})
            for item in linked:
                contact = ground_contact(item, np.asarray(view["K"]), np.asarray(view["c2w"]), ground_z)
                if contact is None:
                    rejected_detections.append(
                        {
                            "view": view["id"],
                            "track": item["track_id"],
                            "reason": "ground contact is clipped, too small, or too near horizon",
                        }
                    )
                    continue
                if item["class_name"] not in ["car", "truck", "bus"]:
                    rejected_detections.append(
                        {
                            "view": view["id"],
                            "track": item["track_id"],
                            "reason": "no validated complete mesh prior for this class",
                        }
                    )
                    continue
                tracks[item["track_id"]].append({**view, **item, "contact": contact.tolist()})
            if n % 12 == 0:
                print(f"Traffic detection {n + 1}/{len(observations['views'])}", flush=True)
    save(detection_path, {"fingerprint": detector_fingerprint, "views": detection_cache})
    save(dest / "detections.json", inventory)
    candidates = []
    for identifier, items in tracks.items():
        items = sorted(items, key=lambda o: o["time"])
        times = np.array([o["time"] for o in items])
        parts = np.split(np.arange(len(times)), np.flatnonzero(np.diff(times) > 0.76) + 1)
        for part_id, part in enumerate(parts):
            candidates.append((identifier, part_id, [items[i] for i in part]))
    priors = classify_candidates(candidates, work)
    accepted = []
    rejected = []
    accepted_source_tracks = set()
    for identifier, part_id, subset in candidates:
        prior = priors.get(f"{identifier}-{part_id}")
        if prior:
            subset = [{**o, "body_prior": prior} for o in subset]
        fit, reason = fit_track(subset, ground_z)
        name = f"traffic-{identifier}-{part_id}"
        if fit is None:
            rejected.append(
                {
                    "id": name,
                    "observations": len(subset),
                    "start": subset[0]["time"],
                    "end": subset[-1]["time"],
                    "reason": reason,
                }
            )
            continue
        # Never place two unjoined camera tracks over the same measured car.
        duplicate = False
        for prior in accepted:
            overlaps = []
            for s in fit["samples"]:
                nearby = min(prior["samples"], key=lambda p: abs(p["t"] - s["t"]))
                if abs(nearby["t"] - s["t"]) < 0.26:
                    overlaps.append(np.linalg.norm(np.asarray(nearby["position"]) - s["position"]))
            if len(overlaps) >= 3 and np.median(overlaps) < 2.5:
                duplicate = True
                break
        if duplicate:
            rejected.append(
                {
                    "id": name,
                    "reason": "overlapping cross-camera identity unresolved; retained existing measured track without duplicate",
                }
            )
            continue
        color = appearance_color(subset)
        asset = dest / (name + ".glb")
        mesh_asset(fit["kind"], fit["dimensions"], color, asset, request["configuration"]["traffic_assets"])
        actor = {
            "id": name,
            "kind": "glb",
            "file": str(asset),
            "dimensions_m": fit["dimensions"],
            "maxGap": 0.76,
            "samples": fit["samples"],
        }
        evidence = {k: v for k, v in fit.items() if k != "samples"}
        evidence.update(
            id=name,
            source_camera=subset[0]["camera"],
            color_rgb=color,
            heading_basis="measured world displacement; no manual front/rear correction",
            geometry_basis="complete licensed detailed class mesh (procedural large truck), metric dimensions fitted by class choice; exact model unobserved",
            asset_sha256=digest(asset),
        )
        save(dest / (name + "-evidence.json"), evidence)
        accepted.append(actor)
        accepted_source_tracks.add(identifier)
    from rig_pipeline.processing.actor_fit import restore_clipped_tracks

    restored, fallback_rejected, fallback = restore_clipped_tracks(
        inventory,
        observations["views"],
        ground_z,
        request["configuration"]["traffic_assets"],
        dest / "clipped-fallback",
        accepted,
        accepted_source_tracks,
        classify=classify_candidates,
    )
    accepted.extend(restored)
    rejected.extend(fallback_rejected)
    manifest = {
        "schema_version": 1,
        "input_sha256": data["input_sha256"],
        "actors": accepted,
        "rejected_tracks": rejected,
        "rejected_detections": rejected_detections,
        "seconds": time.monotonic() - start,
        "sample_hz": 2,
        "clipped_fallback": fallback,
        "policy": {
            "minimum_observations": 5,
            "minimum_span_seconds": 2,
            "max_interpolation_gap_seconds": 0.76,
            "min_motion_speed_mps": 0.8,
            "min_median_box_iou": 0.45,
            "ground_z": ground_z,
            "cross_camera_policy": "independent tracks; suppress spatial duplicate, no unverified identity join",
        },
        "warnings": [
            f"{len(accepted)} bounded traffic tracks reconstructed from this upload; {len(rejected)} candidate track segments were not reliable enough to render.",
            "Traffic meshes use complete class and color priors. Ground-plane depth, exact dimensions and heading remain approximate; no motion is extrapolated beyond measured track support.",
        ],
    }
    save(dest / "detections.json", inventory)
    save(dest / "manifest.json", manifest)
    receipt(
        stage,
        request["fingerprint"],
        [p for p in dest.rglob("*") if p.is_file()],
        start,
        accepted_actors=len(accepted),
        rejected_tracks=len(rejected),
    )
    print(
        json.dumps({"accepted": len(accepted), "rejected": len(rejected), "seconds": manifest["seconds"]}), flush=True
    )


def classify_candidates(candidates, work):
    """Pinned image-language prior chooses body style from source crops only."""
    import torch, hashlib
    from PIL import Image
    from transformers import AutoProcessor, AutoModel
    from worker import save

    model_id = "google/siglip-base-patch16-224"
    revision = "7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed"
    categories = {
        "sedan": "a four door sedan car with a trunk",
        "suv": "a sport utility vehicle or crossover SUV",
        "hatchback": "a small hatchback car",
        "pickup": "a pickup truck with an open cargo bed",
        "minivan": "a passenger minivan",
        "van": "a commercial cargo delivery van",
        "heavy": "a large tractor trailer semi truck, its cab, or an articulated cargo truck",
        "bus": "a bus",
    }
    selected = [
        (f"{i}-{p}", rows) for i, p, rows in candidates if len(rows) >= 5 and rows[-1]["time"] - rows[0]["time"] >= 2
    ]
    if not selected:
        return {}
    fingerprint = hashlib.sha256(json.dumps(selected, sort_keys=True).encode()).hexdigest() + revision
    cache = work / "traffic-classification.json"
    if cache.exists():
        previous = json.loads(cache.read_text())
        if previous["fingerprint"] == fingerprint:
            return previous["priors"]
    processor = AutoProcessor.from_pretrained(model_id, revision=revision, local_files_only=True, use_fast=False)
    model = AutoModel.from_pretrained(model_id, revision=revision, local_files_only=True).eval()
    names = list(categories)
    texts = ["a photo of " + categories[k] + "." for k in names]
    images = []
    owners = []
    for name, rows in selected:
        for obs in sorted(
            rows, key=lambda o: (o["bbox"][2] - o["bbox"][0]) * (o["bbox"][3] - o["bbox"][1]), reverse=True
        )[:3]:
            image = Image.open(obs["image"]).convert("RGB")
            box = np.asarray(obs["bbox"])
            pad = np.maximum((box[2:] - box[:2]) * 0.05, 2)
            crop = np.r_[np.maximum(box[:2] - pad, 0), np.minimum(box[2:] + pad, image.size)]
            images.append(image.crop(tuple(crop)))
            owners.append(name)
    scores = defaultdict(list)
    with torch.inference_mode():
        for start in range(0, len(images), 8):
            inputs = processor(text=texts, images=images[start : start + 8], padding="max_length", return_tensors="pt")
            logits = model(**inputs).logits_per_image.float().numpy()
            for owner, row in zip(owners[start : start + 8], logits):
                scores[owner].append(row)
    priors = {}
    for name, rows in scores.items():
        values = np.mean(rows, axis=0)
        order = np.argsort(values)[::-1]
        priors[name] = {
            "kind": names[order[0]],
            "margin": float(values[order[0]] - values[order[1]]),
            "logits": dict(zip(names, values.astype(float).tolist())),
            "model": model_id,
            "revision": revision,
            "source_crop_count": len(rows),
        }
    save(cache, {"fingerprint": fingerprint, "priors": priors})
    return priors
