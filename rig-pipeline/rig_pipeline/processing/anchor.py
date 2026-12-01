"""Actual-exposure selection for the opt-in distance-midpoint recipe.

Only the chosen source identities change. Camera timestamps and poses remain
those of the original images, and start/end banks retain the same source ticks.
No dependency on an experimental reconstruction runner or provider is required.
"""

from __future__ import annotations

import copy
import json
import numpy as np

CAMERAS = ("front", "back", "left_pillar", "right_pillar", "left_repeater", "right_repeater")
WITNESS_KEYS = (
    "id",
    "camera",
    "anchor_role",
    "source_tick",
    "source_frame_index",
    "source_pts_seconds",
    "time_seconds",
    "image_sha256",
    "K",
    "c2w",
)
SOURCE_KEYS = (
    "camera",
    "source_frame_index",
    "source_pts_seconds",
    "time_seconds",
    "source_video_sha256",
    "image_sha256",
    "K",
    "c2w",
)


def select_middle(actor, sequence, offsets, source_start, *, reserved_ticks=(), endpoint_margin=0.25):
    """Choose each lens independently using its real exposure on the rig clock."""
    samples = actor["samples"]
    times = np.asarray([s["t"] for s in samples], float)
    positions = np.asarray([s["position"] for s in samples], float)
    if (
        len(times) < 2
        or positions.shape != (len(times), 3)
        or not np.isfinite(times).all()
        or not np.isfinite(positions).all()
        or np.any(np.diff(times) <= 0)
        or not np.isfinite([source_start, endpoint_margin]).all()
        or endpoint_margin <= 0
    ):
        raise ValueError("Expected finite increasing metric motion and a positive endpoint margin.")
    if set(sequence["cameras"]) != set(CAMERAS) or set(offsets) != set(CAMERAS):
        raise ValueError("Distance anchor selection requires all six source cameras and clocks.")
    reserved = set(reserved_ticks)
    if any(not isinstance(x, int) or isinstance(x, bool) or x < 0 for x in reserved):
        raise ValueError("Reserved source ticks must be nonnegative integers.")
    distance = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(positions[:, :2], axis=0), axis=1))]
    stationary = distance[-1] < 0.5
    target = float((times[0] + times[-1]) / 2 if stationary else np.interp(distance[-1] / 2, distance, times))
    selected = {}
    for role in CAMERAS:
        rows = sequence["cameras"][role]["samples"]
        offset = float(offsets[role][0])
        if not np.isfinite(offset):
            raise ValueError("A source camera clock offset is nonfinite.")
        forbidden = {
            s["source_frame_index"]
            for s in rows
            if s["sample_id"] in reserved
            or s.get("split") in ("holdout", "test", "reserved")
            or s.get("reserved", False)
        }
        endpoints = {rows[0]["source_frame_index"], rows[-1]["source_frame_index"]}
        candidates = []
        for row in rows:
            actual = float(row["source_pts_seconds"]) + offset - source_start
            if not np.isfinite(actual):
                raise ValueError("Source exposure times must be finite.")
            if (
                row["sample_id"] not in reserved
                and row["source_frame_index"] not in forbidden | endpoints
                and times[0] + endpoint_margin < actual < times[-1] - endpoint_margin
            ):
                candidates.append((row, actual))
        if not candidates:
            raise ValueError(f"{role}: no distinct nonreserved interior source exposure for the spatial anchor.")
        row, actual = min(candidates, key=lambda pair: (abs(pair[1] - target), pair[1], pair[0]["sample_id"]))
        selected[role] = {
            "tick": row["sample_id"],
            "source_frame_index": row["source_frame_index"],
            "source_pts_seconds": row["source_pts_seconds"],
            "actual_time_seconds": actual,
            "target_error_seconds": actual - target,
            "arclength_m": float(np.interp(actual, times, distance)),
        }
    return {
        "version": 1,
        "policy": "distance_midpoint_v1",
        "target_time_seconds": target,
        "route_length_m": float(distance[-1]),
        "target_arclength_m": float(distance[-1] / 2),
        "stationary_time_fallback": bool(stationary),
        "endpoint_margin_seconds": endpoint_margin,
        "selected": selected,
        "reserved_ticks": sorted(reserved),
    }


def plans(selection, end_tick):
    if {0, end_tick} & set(selection["reserved_ticks"]):
        raise ValueError("A reserved source tick conflicts with an unchanged endpoint.")
    result = {}
    for role in CAMERAS:
        tick = selection["selected"][role]["tick"]
        if not 0 < tick < end_tick:
            raise ValueError("Middle source ticks must be distinct from the unchanged endpoints.")
        result[role] = {"context_ticks": [0, tick, end_tick], "target_ticks": []}
    return result


def composite_selection(actor, sequence, offsets, source_start, temporal_ticks, *, reserved_ticks=()):
    """Select a second bank while keeping stationary work exactly reusable.

    A stationary fallback retains the *actual* temporal-middle exposures, not
    the per-camera exposure nearest an invented common 12s timestamp. Aliased
    extraction ticks of an identical source frame likewise reuse its temporal
    tick. Neither case changes the image's timestamp or physical camera pose.
    """
    result = select_middle(actor, sequence, offsets, source_start, reserved_ticks=reserved_ticks)
    if len(temporal_ticks) != 3 or temporal_ticks != sorted(set(temporal_ticks)):
        raise ValueError("Composite preparation requires three distinct temporal anchors.")
    times = np.asarray([s["t"] for s in actor["samples"]], float)
    positions = np.asarray([s["position"] for s in actor["samples"]], float)
    distance = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(positions[:, :2], axis=0), axis=1))]
    for role in CAMERAS:
        rows = sequence["cameras"][role]["samples"]
        by_tick = {row["sample_id"]: row for row in rows}
        forbidden = {
            row["source_frame_index"]
            for row in rows
            if row["sample_id"] in reserved_ticks
            or row.get("split") in ("holdout", "test", "reserved")
            or row.get("reserved", False)
        }
        if any(by_tick[tick]["source_frame_index"] in forbidden for tick in temporal_ticks):
            raise ValueError("A reserved source exposure conflicts with the unchanged temporal R9 bank.")
        primary = by_tick[temporal_ticks[1]]
        chosen = result["selected"][role]
        identical = (
            primary["source_frame_index"] == chosen["source_frame_index"]
            and primary["source_pts_seconds"] == chosen["source_pts_seconds"]
        )
        if result["stationary_time_fallback"] or identical:
            actual = float(primary["source_pts_seconds"]) + float(offsets[role][0]) - source_start
            if (
                primary["source_frame_index"] in forbidden
                or not times[0] + result["endpoint_margin_seconds"]
                < actual
                < times[-1] - result["endpoint_margin_seconds"]
            ):
                raise ValueError("The reusable temporal middle is reserved or outside the interior exposure window.")
            result["selected"][role] = {
                "tick": primary["sample_id"],
                "source_frame_index": primary["source_frame_index"],
                "source_pts_seconds": primary["source_pts_seconds"],
                "actual_time_seconds": actual,
                "target_error_seconds": actual - result["target_time_seconds"],
                "arclength_m": float(np.interp(actual, times, distance)),
            }
    result["stationary_reuse_temporal_middle"] = result["stationary_time_fallback"]
    plans(result, temporal_ticks[-1])
    return result


def source_identity(view, *, masked=False):
    """Exact source/pose identity, independent of bank IDs and paths."""
    keys = SOURCE_KEYS + (("keep_mask_sha256",) if masked else ())
    return json.dumps({k: view[k] for k in keys}, sort_keys=True, allow_nan=False)


def composite_plan(primary, distance, *, masked=False):
    """Verify the two banks share an upload and freeze a checked reuse plan."""
    for key in (
        "fingerprint",
        "input_sha256",
        "world_origin",
        "coordinate_frame",
        "duration_seconds",
        "offset_seconds",
        "render_calibration_path",
        "ego_actor_path",
        "ego_asset_path",
    ):
        if primary[key] != distance[key]:
            raise ValueError(f"Composite banks disagree on their shared {key}.")
    if "anchor_selection" in primary:
        raise ValueError("The primary composite bank must preserve temporal R9 preparation.")
    explicit_context_indices(distance["views"], distance["anchor_selection"])
    if len(primary["views"]) != 18 or len(distance["views"]) != 18:
        raise ValueError("Composite preparation requires two complete 18-view source banks before filtering.")
    per_camera = {}
    for role in CAMERAS:
        old = [v for v in primary["views"] if v["camera"] == role]
        new = [v for v in distance["views"] if v["camera"] == role]
        if len(old) != 3 or len(new) != 3:
            raise ValueError("Each composite bank needs three exposures from each camera.")
        old.sort(key=lambda v: v["time_seconds"])
        new.sort(key=lambda v: v["time_seconds"])
        for view in old + new:
            if view["source_video_sha256"] != primary["input_sha256"][role]:
                raise ValueError("A composite source exposure belongs to another uploaded video.")
        if any(source_identity(old[i], masked=masked) != source_identity(new[i], masked=masked) for i in (0, 2)):
            raise ValueError("The distance bank changed an unchanged endpoint source exposure or pose.")
        per_camera[role] = source_identity(old[1], masked=masked) == source_identity(new[1], masked=masked)
    reuse = all(per_camera.values())
    stationary = distance["anchor_selection"]["stationary_time_fallback"]
    if stationary and not reuse:
        raise ValueError("Stationary composite preparation must reuse the actual temporal middle bank.")
    return {
        "version": 1,
        "policy": "temporal_r9_plus_distance_v1",
        "reuse_primary_neighborhood": reuse,
        "reason": ("stationary_actual_temporal_middle" if stationary else "identical_actual_middle_bank")
        if reuse
        else "distinct_distance_middle_exposures",
        "middle_matches_primary": per_camera,
        "distinct_middle_exposures": sum(not same for same in per_camera.values()),
        "masked_source_identities_verified": masked,
    }


def bind_witnesses(selection, views):
    """Freeze source identities and calibrated poses before masking can omit views."""
    result = copy.deepcopy(selection)
    result["source_witnesses"] = [{k: copy.deepcopy(v[k]) for k in WITNESS_KEYS} for v in views]
    explicit_context_indices(views, result)
    return result


def explicit_context_indices(views, selection):
    """Validate selected image/pose identities, without a temporal-midpoint guard."""
    if selection.get("version") != 1 or selection.get("policy") != "distance_midpoint_v1":
        raise ValueError("Unknown explicit spatial-anchor policy.")
    witnesses = {v["id"]: v for v in selection["source_witnesses"]}
    if len(witnesses) != len(selection["source_witnesses"]):
        raise ValueError("Spatial-anchor source witnesses must have unique identifiers.")
    grouped = {}
    seen_frames = set()
    for index, view in enumerate(views):
        if view.get("split") != "train" or view["id"] not in witnesses:
            raise ValueError("Only witnessed training exposures may condition the spatial recipe.")
        witness = witnesses[view["id"]]
        if any(view.get(k) != witness[k] for k in WITNESS_KEYS):
            raise ValueError("A spatial-anchor source exposure or calibrated pose changed.")
        frame_key = (view["camera"], view["source_frame_index"])
        if frame_key in seen_frames or view["source_tick"] in selection["reserved_ticks"]:
            raise ValueError("Spatial conditioning repeats or includes a reserved source exposure.")
        seen_frames.add(frame_key)
        key = (view["camera"], view["anchor_role"])
        if key in grouped or view["camera"] not in CAMERAS or view["anchor_role"] not in ("start", "middle", "end"):
            raise ValueError("Spatial anchors require unique start/middle/end source identities per camera.")
        grouped[key] = index
    required = [
        ("front", "start"),
        ("back", "start"),
        *[(r, "middle") for r in CAMERAS],
        ("front", "end"),
        ("back", "end"),
    ]
    if any(key not in grouped for key in required) or not 10 <= len(views) <= 18:
        raise ValueError(
            "The spatial recipe requires front/back endpoints and all six selected middle exposures after masking."
        )
    for role in CAMERAS:
        view = views[grouped[(role, "middle")]]
        chosen = selection["selected"][role]
        if (
            view["source_tick"] != chosen["tick"]
            or view["source_frame_index"] != chosen["source_frame_index"]
            or view["source_pts_seconds"] != chosen["source_pts_seconds"]
            or abs(view["time_seconds"] - chosen["actual_time_seconds"]) > 1e-8
        ):
            raise ValueError("The actual middle exposure differs from the accepted distance selection.")
    return [grouped[key] for key in required]
