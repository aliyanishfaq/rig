"""Bounded silhouette registration for prominent clipped moving traffic.

Candidate IDs/windows/dimensions are inferred from cached per-camera tracks.
No cross-camera association is performed. Geometry success is not heading or
identity approval; ambiguous candidates are retained for review, not published.
"""

from pathlib import Path
import hashlib, json, math, time
from dataclasses import dataclass
import cv2, numpy as np, trimesh
from scipy.optimize import differential_evolution
from scipy.spatial import ConvexHull

PRIORS = {"hatchback": ((4.4, 1.78, 1.48), 1.75), "suv": ((4.7, 1.88, 1.72), 1.88)}


def angle(a):
    return math.atan2(math.sin(a), math.cos(a))


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def dump(p, v):
    Path(p).write_text(json.dumps(v, indent=2) + "\n")


def silhouette_iou(a, b):
    return float((a & b).sum() / max(1, (a | b).sum()))


def ground_witness(o, z):
    # Side clipping is allowed; bottom clipping/horizon are not ground evidence.
    p = np.asarray(o["polygon"], float)
    k = np.asarray(o["K"])
    pose = np.asarray(o["c2w"])
    if len(p) < 3 or p[:, 1].max() >= 414:
        return None
    band = p[p[:, 1] >= np.quantile(p[:, 1], 0.80)]
    uv = np.array([np.median(band[:, 0]), np.max(p[:, 1]), 1.0])
    ray = pose[:3, :3] @ np.linalg.solve(k, uv)
    if ray[2] >= -0.018:
        return None
    t = (z - pose[2, 3]) / ray[2]
    if not 0 < t < 70:
        return None
    return pose[:3, 3] + ray * t


@dataclass
class Hull:
    vertices: np.ndarray
    edges: np.ndarray
    prior: np.ndarray
    kind: str
    source: Path


def mesh_prior(kind, library):
    dimensions, body_width = PRIORS[kind]
    source = Path(library) / f"{kind}-normalized.glb"
    scene = trimesh.load(source, force="scene")
    v = []
    for node in scene.graph.nodes_geometry:
        matrix, name = scene.graph[node]
        v.append(np.einsum("ni,ji->nj", scene.geometry[name].vertices, matrix[:3, :3]) + matrix[:3, 3])
    xyz = np.concatenate(v)
    xyz = xyz[ConvexHull(xyz).vertices]
    hull = ConvexHull(xyz)
    edges = np.unique(
        np.sort(
            np.concatenate([hull.simplices[:, [0, 1]], hull.simplices[:, [1, 2]], hull.simplices[:, [2, 0]]]), axis=1
        ),
        axis=0,
    )
    return Hull(
        xyz / np.array([scene.extents[0], body_width, scene.extents[2]]), edges, np.asarray(dimensions), kind, source
    )


def prep_observation(o):
    out = dict(o)
    mask = np.zeros((208, 320), np.uint8)
    cv2.fillPoly(mask, [np.rint(np.asarray(o["polygon"]) / 2).astype(np.int32)], 1)
    out["_mask"] = mask.astype(bool)
    out["_pose"] = np.asarray(o["c2w"])
    out["_K"] = np.asarray(o["K"])
    return out


def mask_for(hull, p, ground, o):
    x, y, yaw, *dim = p
    c, s = math.cos(yaw), math.sin(yaw)
    r = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    xyz = np.einsum("ni,ji->nj", hull.vertices * dim, r) + [x, y, ground]
    pose = o["_pose"]
    k = o["_K"]
    cam = np.einsum("ni,ij->nj", xyz - pose[:3, 3], pose[:3, :3])
    inside = cam[:, 2] > 0.1
    result = np.zeros((208, 320), np.uint8)
    if not inside.any():
        return result.astype(bool)
    edges = hull.edges[inside[hull.edges[:, 0]] != inside[hull.edges[:, 1]]]
    points = cam[inside]
    if len(edges):
        a, b = cam[edges[:, 0]], cam[edges[:, 1]]
        w = (0.1 - a[:, 2]) / (b[:, 2] - a[:, 2])
        points = np.r_[points, a + (b - a) * w[:, None]]
    uv = points[:, :2] / points[:, 2:] * [k[0, 0], k[1, 1]] + k[:2, 2]
    contour = cv2.convexHull(np.clip(np.rint(uv / 2), -100000, 100000).astype(np.int32))
    cv2.fillConvexPoly(result, contour, 1)
    return result.astype(bool)


def fit(hull, items, ground, bounds, *, deadline, seed=42, maxiter=65):
    def objective(p):
        scores = [silhouette_iou(mask_for(hull, p, ground, o), o["_mask"]) for o in items]
        return 1 - float(np.mean(scores)) + 0.035 * float(np.mean(np.log(np.asarray(p[3:]) / hull.prior) ** 2))

    result = differential_evolution(
        objective,
        bounds,
        seed=seed,
        popsize=6,
        maxiter=maxiter,
        tol=0.001,
        polish=False,
        callback=lambda *_: time.monotonic() > deadline,
        workers=1,
    )
    return result.x, {
        "objective": float(result.fun),
        "evaluations": int(result.nfev),
        "budget_exhausted": time.monotonic() > deadline,
    }


def split_gaps(items, max_gap=0.76):
    groups = []
    for o in sorted(items, key=lambda o: o["time"]):
        if not groups or o["time"] - groups[-1][-1]["time"] > max_gap:
            groups.append([])
        groups[-1].append(o)
    return groups


def choose_motion(positions, yaws, times, scores):
    p = np.asarray(positions)
    t = np.asarray(times)
    yaw = np.unwrap(yaws)
    if len(t) < 3 or np.any(np.diff(t) <= 0):
        return {"accepted": False, "reason": "insufficient temporal support"}
    velocity = np.diff(p, axis=0) / np.diff(t)[:, None]
    speed = np.linalg.norm(velocity, axis=1)
    turn = np.abs(np.diff(yaw)) / np.diff(t)
    displacement = float(np.linalg.norm(p[-1] - p[0]))
    moving = speed > 1.0
    direction = np.c_[np.cos(yaw[:-1]), np.sin(yaw[:-1])]
    alignment = np.sum(direction * velocity, axis=1) / np.maximum(speed, 1e-6)
    signed = float(np.median(alignment[moving])) if np.count_nonzero(moving) >= 3 else None
    geometry = (
        min(scores) >= 0.50
        and np.median(scores) >= 0.72
        and np.quantile(speed, 0.95) < 18
        and np.quantile(turn, 0.95) < 1.0
    )
    return {
        "accepted": bool(geometry),
        "displacement_m": displacement,
        "max_speed_mps": float(max(speed)),
        "p95_speed_mps": float(np.quantile(speed, 0.95)),
        "p95_yaw_rate_rad_s": float(np.quantile(turn, 0.95)),
        "heading_motion_alignment": signed,
        "heading_evidence": "trajectory supports current front direction"
        if signed is not None and signed > 0.7
        else "trajectory suggests front/back reversal"
        if signed is not None and signed < -0.7
        else "ambiguous; appearance witness required",
    }


def motion_onset(
    fixed_scores, moving_scores, centroid_residuals, positions, times, initial_count, moving_centroid_residuals=None
):
    """Choose added motion only when it beats static residual plus measured noise.

    Fixed-shape moving model adds3 pose parameters. Its improvement must exceed
    the early-window fit advantage, boundary-centroid noise, and metric jitter,
    then persist for two observations. Metric range jitter is recorded, not used
    as an onset veto; the caller separately requires whole-track displacement.
    This is a diagnostic model selection gate,
    not a formal independent-pixel likelihood ratio.
    """
    gains = np.asarray(moving_scores) - np.asarray(fixed_scores)
    residuals = np.asarray(centroid_residuals)
    points = np.asarray(positions)
    n = min(initial_count, len(times))
    center = np.median(residuals[:n], axis=0)
    origin = np.median(points[:n], axis=0)
    mad = lambda x: float(np.median(np.abs(x - np.median(x)))) * 1.4826
    gain_baseline = float(np.median(gains[:n]))
    gain_threshold = max(0.02, 3 * mad(gains[:n]))
    moving_residuals = (
        np.asarray(moving_centroid_residuals) if moving_centroid_residuals is not None else np.zeros_like(residuals)
    )
    moving_center = np.median(moving_residuals[:n], axis=0)
    fixed_error = np.sum((residuals - center) ** 2, axis=1)
    moving_error = np.sum((moving_residuals - moving_center) ** 2, axis=1)
    residual_gain = fixed_error - moving_error
    residual_baseline = float(np.median(residual_gain[:n]))
    residual_penalty = max(2.25, 3 * mad(residual_gain[:n]))
    edge_noise = np.linalg.norm(residuals[:n] - center, axis=1)
    edge_threshold = max(1.5, 3 * mad(edge_noise))
    pos_noise = np.linalg.norm(points[:n] - origin, axis=1)
    position_threshold = max(0.30, 3 * mad(pos_noise))
    evidence = []
    for i, t in enumerate(times):
        edge = float(np.linalg.norm(residuals[i] - center))
        distance = float(np.linalg.norm(points[i] - origin))
        gain = float(gains[i] - gain_baseline)
        evidence.append(
            {
                "time": t,
                "added_pose_model_iou_gain_above_baseline": gain,
                "fixed_boundary_centroid_shift_px_320": edge,
                "fitted_position_shift_m": distance,
                "fixed_centroid_residual_squared_px": float(fixed_error[i]),
                "moving_centroid_residual_squared_px": float(moving_error[i]),
                "residual_model_gain_above_baseline": float(residual_gain[i] - residual_baseline),
                "supports_motion": bool(
                    i >= n
                    and (
                        gain > gain_threshold
                        or (residual_gain[i] - residual_baseline > residual_penalty and gain > -0.02)
                    )
                    and edge > edge_threshold
                ),
            }
        )
    start = None
    for i in range(n, len(times) - 1):
        if evidence[i]["supports_motion"] and evidence[i + 1]["supports_motion"] and times[i + 1] - times[i] <= 1.1:
            start = i
            break
    return start, {
        "gain_threshold_above_baseline": gain_threshold,
        "early_moving_model_gain_baseline": gain_baseline,
        "centroid_residual_model_penalty_squared_px": residual_penalty,
        "centroid_residual_gain_baseline": residual_baseline,
        "boundary_centroid_threshold_px_320": edge_threshold,
        "position_threshold_m": position_threshold,
        "position_threshold_is_diagnostic_only": True,
        "initial_noise_observations": n,
        "two_consecutive_witnesses_required": True,
        "observations": evidence,
    }


def mask_centroid(mask):
    v, u = np.nonzero(mask)
    return np.array([float(np.mean(u)), float(np.mean(v))]) if len(u) else np.array([10000.0, 10000.0])


def fit_track(items, ground, hulls, budget=30):
    started = time.monotonic()
    deadline = started + budget
    items = [prep_observation(o) for o in items]
    times = [o["time"] for o in items]
    initial = [o for o in items if o["time"] <= times[0] + 2.0]
    initial = initial[:5]
    witnesses = [ground_witness(o, ground) for o in initial]
    witnesses = [v for v in witnesses if v is not None]
    if not witnesses:
        return {"status": "rejected", "reason": "no valid ground witness; side clipping alone is not a rejection"}
    contact = np.median(witnesses, axis=0)
    distance = np.linalg.norm(contact - items[0]["_pose"][:3, 3])
    choices = []
    for hull in hulls:
        radius = float(max(hull.prior[0] + 1, distance * 0.2))
        bounds = [
            (contact[0] - radius, contact[0] + radius),
            (contact[1] - radius, contact[1] + radius),
            (-math.pi, math.pi),
            *[(d * 0.88, d * 1.12) for d in hull.prior],
        ]
        p, meta = fit(hull, initial, ground, bounds, deadline=min(deadline, time.monotonic() + budget * 0.20))
        choices.append((meta["objective"], hull, p, meta))
    _, hull, p, meta = min(choices, key=lambda row: row[0])
    initial_p = p.copy()
    fixed_masks = [mask_for(hull, p, ground, o) for o in items]
    fixed_scores = [silhouette_iou(predicted, o["_mask"]) for predicted, o in zip(fixed_masks, items)]
    residual_centers = [
        mask_centroid(o["_mask"]) - mask_centroid(predicted) for o, predicted in zip(items, fixed_masks)
    ]
    raw_positions = []
    raw_yaws = []
    raw_scores = []
    moving_residual_centers = []
    previous = p.copy()
    previous_t = times[0]
    for i, o in enumerate(items):
        if time.monotonic() >= deadline:
            return {
                "status": "budget_exhausted",
                "observations_fitted": len(raw_scores),
                "seconds": time.monotonic() - started,
                "automatic_publication": False,
            }
        dt = max(0.1, o["time"] - previous_t)
        travel = min(8, max(1.25, 12 * dt))
        witness = ground_witness(o, ground)
        lo = previous[:2] - travel
        hi = previous[:2] + travel
        if witness is not None:
            radius = float(hull.prior[0] + 2)
            lo = np.maximum(lo, witness[:2] - radius)
            hi = np.minimum(hi, witness[:2] + radius)
        if np.any(hi <= lo):
            return {"status": "rejected", "reason": "ground and temporal bounds disagree"}
        bounds = [
            (lo[0], hi[0]),
            (lo[1], hi[1]),
            (previous[2] - 0.5, previous[2] + 0.5),
            *[(d, d) for d in initial_p[3:]],
        ]
        current, _ = fit(hull, [o], ground, bounds, deadline=deadline, maxiter=30)
        predicted = mask_for(hull, current, ground, o)
        moving_residual_centers.append(mask_centroid(o["_mask"]) - mask_centroid(predicted))
        score = silhouette_iou(predicted, o["_mask"])
        raw_positions.append(current[:2].tolist())
        raw_yaws.append(float(current[2]))
        raw_scores.append(score)
        previous = current
        previous_t = o["time"]
    onset, model_comparison = motion_onset(
        fixed_scores, raw_scores, residual_centers, raw_positions, times, len(initial), moving_residual_centers
    )
    if onset is None:
        positions = [initial_p[:2].tolist()] * len(items)
        yaws = [float(initial_p[2])] * len(items)
        scores = fixed_scores
        mode = "static"
        prefix = len(items)
    else:
        prefix = onset
        positions = [initial_p[:2].tolist()] * prefix + raw_positions[prefix:]
        yaws = [float(initial_p[2])] * prefix + raw_yaws[prefix:]
        scores = fixed_scores[:prefix] + raw_scores[prefix:]
        mode = "moving_or_stop_then_move"
    metrics = choose_motion(positions, yaws, times, scores)
    geometry = bool(metrics["accepted"])
    # Static silhouettes cannot reliably distinguish a vehicle's front and rear.
    heading_ok = (
        mode != "static"
        and metrics.get("heading_motion_alignment") is not None
        and metrics["heading_motion_alignment"] > 0.7
    )
    return {
        "status": "candidate",
        "mode": mode,
        "geometry_gate": geometry,
        "automatic_publication": False,
        "orientation_resolved_by_motion": bool(heading_ok),
        "manual_choices": [],
        "cross_camera_join": False,
        "class_prior": hull.kind,
        "class_prior_sha256": digest(hull.source),
        "dimensions_m": initial_p[3:].tolist(),
        "static_prefix_end_seconds": times[prefix - 1] if prefix else None,
        "motion_model_comparison": model_comparison,
        "silhouette_iou": {"min": float(min(scores)), "median": float(np.median(scores))},
        "motion": metrics,
        "seconds": time.monotonic() - started,
        "samples": [
            {
                "t": t,
                "position": [float(v[0]), float(v[1]), ground],
                "yaw": angle(y),
                "silhouette_iou": float(score),
                "view": o["id"],
            }
            for t, v, y, score, o in zip(times, positions, yaws, scores, items)
        ],
        "review_requirements": [
            "Full mesh silhouette and source appearance must be checked; optimizer uses a convex hull.",
            "No cross-camera deduplication: overlapping candidates may depict the same vehicle.",
            "Resolve source front/rear appearance when motion is insufficient; geometry score is not identity approval.",
            "Flat ground and fixed calibration make metric pose approximate.",
        ],
    }


def mesh_arrays(path):
    scene = trimesh.load(path, force="scene")
    vertices = []
    faces = []
    offset = 0
    for node in scene.graph.nodes_geometry:
        matrix, name = scene.graph[node]
        mesh = scene.geometry[name]
        v = np.einsum("ni,ji->nj", mesh.vertices, matrix[:3, :3]) + matrix[:3, 3]
        vertices.append(v)
        faces.append(mesh.faces + offset)
        offset += len(v)
    return np.concatenate(vertices), np.concatenate(faces)


def clipped_triangle(points, near=0.08):
    result = []
    for a, b in zip(points, np.roll(points, -1, axis=0)):
        ai = a[2] >= near
        bi = b[2] >= near
        if ai:
            result.append(a)
        if ai != bi:
            result.append(a + (b - a) * (near - a[2]) / (b[2] - a[2]))
    return np.asarray(result)


def silhouette(vertices, faces, sample, observation):
    """Rasterize the full mesh; batch projection keeps validation inexpensive."""
    c, s = math.cos(sample["yaw"]), math.sin(sample["yaw"])
    rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    xyz = np.einsum("ni,ji->nj", vertices, rotation) + sample["position"]
    pose, K = np.asarray(observation["c2w"]), np.asarray(observation["K"])
    camera = np.einsum("ni,ij->nj", xyz - pose[:3, 3], pose[:3, :3])
    mask = np.zeros((416, 640), np.uint8)
    depths = camera[faces, 2]
    front = np.all(depths >= 0.08, axis=1)
    projected = camera[:, :2] / np.maximum(camera[:, 2:], 0.08) * [K[0, 0], K[1, 1]] + K[:2, 2]
    triangles = projected[faces[front]]
    if len(triangles):
        low, high = triangles.min(axis=1), triangles.max(axis=1)
        visible = (high[:, 0] >= 0) & (low[:, 0] < 640) & (high[:, 1] >= 0) & (low[:, 1] < 416)
        polygons = np.clip(np.rint(triangles[visible]), -100000, 100000).astype(np.int32)
        for polygon in polygons:
            cv2.fillConvexPoly(mask, polygon, 1)
    # Only triangles intersecting the near plane need individual clipping.
    for face in faces[(~front) & np.any(depths >= 0.08, axis=1)]:
        points = clipped_triangle(camera[face])
        uv = points[:, :2] / points[:, 2:] * [K[0, 0], K[1, 1]] + K[:2, 2]
        if uv[:, 0].max() < 0 or uv[:, 0].min() >= 640 or uv[:, 1].max() < 0 or uv[:, 1].min() >= 416:
            continue
        cv2.fillConvexPoly(mask, np.clip(np.rint(uv), -100000, 100000).astype(np.int32), 1)
    return mask.astype(bool)


def dynamics(samples):
    times = np.array([s["t"] for s in samples])
    positions = np.array([s["position"][:2] for s in samples])
    yaw = np.unwrap([s["yaw"] for s in samples])
    dt = np.diff(times)
    velocity = np.diff(positions, axis=0) / dt[:, None]
    middle_dt = np.diff((times[:-1] + times[1:]) / 2)
    acceleration = np.diff(velocity, axis=0) / middle_dt[:, None]
    angular_acceleration = np.diff(np.diff(yaw) / dt) / middle_dt
    magnitudes = np.linalg.norm(acceleration, axis=1)
    return {
        "max_speed_mps": float(np.linalg.norm(velocity, axis=1).max()),
        "p95_acceleration_mps2": float(np.quantile(magnitudes, 0.95)),
        "max_acceleration_mps2": float(magnitudes.max()),
        "smoothness_cost": float(np.mean(acceleration**2) + 4 * np.mean(angular_acceleration**2)),
    }


def smooth_candidate(candidate, items, hull, deadline):
    """Retain a smoother path only if every measured silhouette still agrees."""
    from scipy.signal import savgol_filter
    import copy

    result = copy.deepcopy(candidate)
    raw = candidate["samples"]
    times = np.array([s["t"] for s in raw])
    positions = np.array([s["position"] for s in raw])
    yaw = np.unwrap([s["yaw"] for s in raw])
    scores = np.array([s["silhouette_iou"] for s in raw])
    grid = np.linspace(times[0], times[-1], max(5, round((times[-1] - times[0]) / 0.5) + 1))
    curve = np.column_stack([np.interp(grid, times, positions[:, i]) for i in range(2)] + [np.interp(grid, times, yaw)])
    prepared = {o["id"]: prep_observation(o) for o in items}
    best = (dynamics(raw)["smoothness_cost"], None, raw, scores)
    for window in (5, 7):
        if window > len(grid):
            continue
        filtered = savgol_filter(curve, window, 2, axis=0)
        proposal = np.column_stack([np.interp(times, grid, filtered[:, i]) for i in range(3)])
        for strength in (0.25, 0.5, 0.75, 1.0):
            if time.monotonic() >= deadline:
                raise TimeoutError("Clipped actor fitting time budget exhausted")
            values = np.column_stack([positions[:, :2], yaw]) * (1 - strength) + proposal * strength
            stop = candidate.get("static_prefix_end_seconds")
            if stop is not None:
                values[times <= stop + 1e-6] = np.r_[positions[0, :2], yaw[0]]
            shift = float(np.linalg.norm(values[:, :2] - positions[:, :2], axis=1).max())
            rotation = float(np.abs(values[:, 2] - yaw).max())
            if shift > 1.0 or rotation > 0.18:
                continue
            fitted, checks = [], []
            for sample, value in zip(raw, values):
                obs = prepared[sample["view"]]
                mask = mask_for(hull, [*value, *candidate["dimensions_m"]], sample["position"][2], obs)
                score = silhouette_iou(mask, obs["_mask"])
                checks.append(score)
                fitted.append(
                    {
                        **sample,
                        "position": [*map(float, value[:2]), sample["position"][2]],
                        "yaw": angle(value[2]),
                        "silhouette_iou": score,
                    }
                )
            checks = np.asarray(checks)
            stats = dynamics(fitted)
            if (
                checks.min() >= max(0.65, scores.min() - 0.04)
                and (scores - checks).max() <= 0.04
                and stats["smoothness_cost"] < best[0]
            ):
                best = (
                    stats["smoothness_cost"],
                    {
                        "window": window,
                        "strength": strength,
                        "max_position_change_m": shift,
                        "max_yaw_change_rad": rotation,
                        "max_individual_iou_drop": float((scores - checks).max()),
                    },
                    fitted,
                    checks,
                )
    result["samples"] = best[2]
    result["silhouette_iou"] = {"min": float(min(best[3])), "median": float(np.median(best[3]))}
    result["temporal_smoothing"] = {
        "selected": best[1],
        "raw_dynamics": dynamics(raw),
        "final_dynamics": dynamics(best[2]),
    }
    result["motion"] = choose_motion([s["position"][:2] for s in best[2]], [s["yaw"] for s in best[2]], times, best[3])
    result["orientation_resolved_by_motion"] = (
        result["motion"].get("heading_motion_alignment") is not None
        and result["motion"]["heading_motion_alignment"] > 0.7
    )
    final = result["temporal_smoothing"]["final_dynamics"]
    result["geometry_gate"] = bool(
        result["motion"]["accepted"] and final["p95_acceleration_mps2"] < 12 and final["max_acceleration_mps2"] < 25
    )
    return result


def candidate_groups(inventory, views, existing_track_ids=(), max_candidates=2):
    """Select bounded prominent side-clipped identities, never join cameras."""
    from collections import defaultdict
    import re

    bank = {v["id"]: v for v in views}
    groups = defaultdict(list)
    for row in inventory:
        view = bank[row["view"]]
        for item in row["detections"]:
            identifier = item["track_id"]
            if identifier in existing_track_ids or not re.fullmatch(r"[A-Za-z0-9_-]+", identifier):
                continue
            if item.get("class_name") != "car" or item.get("confidence", 0) < 0.75:
                continue
            groups[(view["camera"], identifier)].append({**view, **item})
    selected = []
    for (_, identifier), rows in groups.items():
        for part, items in enumerate(split_gaps(rows)):
            if len(items) < 8 or items[-1]["time"] - items[0]["time"] < 3:
                continue
            clipped = [o["bbox"][0] < 4 or o["bbox"][2] >= 636 for o in items]
            area = float(np.median([abs(cv2.contourArea(np.asarray(o["polygon"], np.float32))) for o in items]))
            if np.mean(clipped) < 0.5 or area < 600:
                continue
            selected.append((area * len(items), identifier, part, items))
    selected.sort(key=lambda r: (-r[0], r[1], r[2]))
    return [(identifier, part, items) for _, identifier, part, items in selected[:max_candidates]]


def overlaps_existing(samples, actors):
    """Suppress a possible duplicate rather than inventing a cross-camera join."""
    for actor in actors:
        distances = []
        for sample in samples:
            nearby = min(actor["samples"], key=lambda s: abs(s["t"] - sample["t"]))
            if abs(nearby["t"] - sample["t"]) < 0.26:
                distances.append(np.linalg.norm(np.asarray(nearby["position"]) - sample["position"]))
        if len(distances) >= 3 and np.median(distances) < 2.5:
            return True
    return False


def restore_clipped_tracks(
    inventory,
    views,
    ground_z,
    library,
    output,
    accepted,
    existing_track_ids=(),
    classify=None,
    max_candidates=2,
    max_seconds=60.0,
):
    """Optional bounded fallback, preserving the existing accepted actor bank.

    Only source-supported moving tracks with a motion heading witness and full
    mesh reprojection survive. Stationary and ambiguous candidates stay rejected.
    Returned actors are not a user quality approval.
    """
    from .traffic import appearance_color, mesh_asset

    if not math.isfinite(max_seconds) or not 1 <= max_seconds <= 120 or not 0 <= max_candidates <= 3:
        raise ValueError("Invalid clipped actor work budget")
    started = time.monotonic()
    deadline = started + max_seconds
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    selected = candidate_groups(inventory, views, existing_track_ids, max_candidates)
    priors = classify(selected, output) if classify and selected else {}
    actors, rejected = [], []
    hulls = [mesh_prior(kind, library) for kind in PRIORS] if selected else []
    for identifier, part, items in selected:
        name = f"traffic-clipped-{identifier}-{part}"
        prior = priors.get(f"{identifier}-{part}", {})
        if prior.get("kind") in ("heavy", "bus", "van", "minivan", "pickup"):
            rejected.append({"id": name, "reason": "source body style is outside the validated clipped-car priors"})
            continue
        if time.monotonic() >= deadline:
            rejected.append({"id": name, "reason": "clipped actor work budget exhausted"})
            continue
        asset = output / (name + ".glb")
        try:
            candidate = fit_track(items, ground_z, hulls, min(25.0, deadline - time.monotonic()))
            if candidate.get("status") != "candidate" or candidate.get("mode") == "static":
                raise ValueError("a supported moving trajectory was not established")
            hull = next(h for h in hulls if h.kind == candidate["class_prior"])
            candidate = smooth_candidate(candidate, items, hull, deadline)
            if (
                not candidate["geometry_gate"]
                or not candidate["orientation_resolved_by_motion"]
                or candidate["motion"]["displacement_m"] < 2.5
            ):
                raise ValueError("motion, heading or temporal consistency is ambiguous")
            if overlaps_existing(candidate["samples"], [*accepted, *actors]):
                raise ValueError("possible existing cross-camera identity; retained accepted actor without duplicate")
            color = appearance_color(items)
            mesh_asset(candidate["class_prior"], candidate["dimensions_m"], color, asset, library)
            vertices, faces = mesh_arrays(asset)
            by_id = {o["id"]: o for o in items}
            checks = []
            for sample in candidate["samples"]:
                if time.monotonic() >= deadline:
                    raise TimeoutError("full mesh validation exceeded clipped actor work budget")
                obs = by_id[sample["view"]]
                predicted = silhouette(vertices, faces, sample, obs)
                target = np.zeros((416, 640), np.uint8)
                cv2.fillPoly(target, [np.asarray(obs["polygon"], np.int32)], 1)
                checks.append(
                    {
                        "view": obs["id"],
                        "time": obs["time"],
                        "silhouette_iou": silhouette_iou(predicted, target.astype(bool)),
                    }
                )
            values = [r["silhouette_iou"] for r in checks]
            if min(values) < 0.6 or np.median(values) < 0.75:
                raise ValueError("complete mesh does not retain source silhouette agreement")
            samples = [{k: sample[k] for k in ("t", "position", "yaw")} for sample in candidate["samples"]]
            actor = {
                "id": name,
                "kind": "glb",
                "file": str(asset),
                "dimensions_m": candidate["dimensions_m"],
                "maxGap": 0.76,
                "samples": samples,
            }
            candidate.pop("automatic_publication", None)
            evidence = {
                **candidate,
                "id": name,
                "source_track": identifier,
                "source_camera": items[0]["camera"],
                "body_style_prior": prior,
                "color_rgb": color,
                "asset_sha256": digest(asset),
                "full_mesh_checks": checks,
                "source_observations": items,
                "heading_basis": "fixed/moving residual comparison plus measured trajectory direction",
                "automatic_quality_approval": False,
            }
            dump(output / (name + "-evidence.json"), evidence)
            actors.append(actor)
        except (ValueError, RuntimeError, TimeoutError) as error:
            asset.unlink(missing_ok=True)
            rejected.append(
                {
                    "id": name,
                    "start": items[0]["time"],
                    "end": items[-1]["time"],
                    "observations": len(items),
                    "reason": str(error),
                }
            )
    report = {
        "selected_candidates": len(selected),
        "accepted_actors": len(actors),
        "rejected": rejected,
        "seconds": time.monotonic() - started,
        "max_candidates": max_candidates,
        "max_seconds": max_seconds,
        "policy": "Prominent side-clipped cars only; same per-camera identity and fixed complete mesh. "
        "No cross-camera joins or stationary restoration; source support gaps remain split.",
        "quality_approved": False,
    }
    dump(output / "fallback-receipt.json", report)
    return actors, rejected, report
