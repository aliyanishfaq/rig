"""Numerical stage worker. Never import COLMAP and PyTorch in one process."""

from pathlib import Path
import argparse
import hashlib
import json
import shutil
import subprocess
import time


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def cached(path, fingerprint):
    if not path.exists():
        return False
    value = json.loads(path.read_text())
    if value["fingerprint"] != fingerprint:
        raise ValueError("Stage fingerprint changed")
    for item in value["outputs"]:
        p = Path(item["path"])
        if not p.is_file() or digest(p) != item["sha256"]:
            raise ValueError(f"Completed stage output changed: {p.name}")
    print("Reused verified stage", path.name, flush=True)
    return True


def receipt(path, fingerprint, outputs, start, **details):
    save(
        path,
        {
            "fingerprint": fingerprint,
            "seconds": time.monotonic() - start,
            "outputs": [{"path": str(Path(p).resolve()), "sha256": digest(p)} for p in outputs],
            **details,
        },
    )


def fresh(path):
    """Only the worker's named partial stage directories may be recreated."""
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def source_views(observed, meta, camera_plans, archive, input_sha256, *, witnessed=False):
    """Build manifests from real rectified exposures without retiming their poses."""
    from rig_pipeline.processing import CAMERAS

    views, outputs = [], []
    for group in range(3):
        for name in CAMERAS:
            tick = camera_plans[name]["context_ticks"][group]
            camera = observed["cameras"][name]
            frame = next(f for f in camera["frames"] if f["tick"] == tick)
            evidence = next(f for f in meta["cameras"][name]["samples"] if f["sample_id"] == tick)
            if frame["source_frame"] != evidence["source_frame_index"]:
                raise ValueError("A calibrated source exposure changed identity.")
            image, valid = archive / "inputs" / name / f"{tick:03}.jpg", archive / f"valid-{name}.png"
            views.append(
                {
                    "id": f"{tick:03}-{name}",
                    "camera": name,
                    "time_seconds": frame["t"],
                    "image_path": str(image.resolve()),
                    "valid_mask_path": str(valid.resolve()),
                    "image_sha256": digest(image),
                    "K": camera["K"],
                    "c2w": frame["c2w"],
                    "width": 640,
                    "height": 416,
                    "split": "train",
                    "source_frame_index": frame["source_frame"],
                    "source_pts_seconds": evidence["source_pts_seconds"],
                    "source_video_sha256": input_sha256[name],
                }
            )
            if witnessed:
                views[-1].update(anchor_role=("start", "middle", "end")[group], source_tick=tick)
            outputs.extend([image, valid])
    return views, outputs


def camera_bank(cameras, camera_plans):
    """Filter the shared rectification pass without changing individual records."""
    import copy

    result = copy.deepcopy(cameras)
    for name, camera in result.items():
        ticks = camera_plans[name]["context_ticks"]
        camera["frames"] = [f for f in camera["frames"] if f["tick"] in ticks]
        if {f["tick"] for f in camera["frames"]} != set(ticks):
            raise ValueError("Missing real exposure from a calibrated source bank.")
    return result


def prepare(request):
    import copy
    from concurrent.futures import ThreadPoolExecutor
    import numpy as np
    import pycolmap
    from rig_pipeline.reconstruction.cross_clip.prepare import load_lenses
    from rig_pipeline.reconstruction.drive_replay.reconstruct import supplied_clips
    from rig_pipeline.reconstruction.drive_replay.geometry import Motion, mounting_poses
    from rig_pipeline.reconstruction.drive_replay.stationary import StationaryMotion
    from rig_pipeline.reconstruction.drive_replay.prepare import camera_frames
    from rig_pipeline.reconstruction.prepare_sequence import prepare as extract
    from rig_pipeline.reconstruction.generative_street.input import calibration
    from rig_pipeline.reconstruction.generative_street.ego import export as export_ego
    from rig_pipeline.reconstruction.sequence import CAMERAS
    from rig_pipeline.reconstruction.telemetry_timing import MissingTelemetryError

    start = time.monotonic()
    work, cfg = Path(request["work"]), request["configuration"]
    fingerprint = request["fingerprint"]
    stage = work / "prepare-stage.json"
    if cached(stage, fingerprint):
        return
    duration, offset = cfg["duration_seconds"], cfg["offset_seconds"]
    event, segment, clips = supplied_clips([Path(request["inputs"][c]) for c in CAMERAS], "uploaded-drive")
    sequence = work / "sequence"
    if sequence.exists():
        shutil.rmtree(sequence)
    extract(event, segment, clips, offset, duration + 0.125, 8, 960, sequence)
    meta = json.loads((sequence / "sequence.json").read_text())
    try:
        motion = Motion(meta)
        motion_source = "Tesla SEI speed and heading integrated on the uploaded presentation clock"
    except MissingTelemetryError:
        support = sorted(set([*range(0, round(duration * 8) + 1, 8), round(duration * 8)]))
        motion = StationaryMotion(meta, sequence, support)
        motion_source = "Stationary pose supported by multi-camera optical flow; no invented vehicle travel"
    selected = sorted(set([0, round(duration * 4), round(duration * 8)]))
    body_offset = (-0.55, 0.0, 0.0)
    anchor_selection = distance_selection = None
    from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE

    composite = cfg.get("street_recipe") == COMPOSITE_STREET_RECIPE
    if cfg.get("street_recipe") == COMPOSITE_STREET_RECIPE:
        from rig_pipeline.processing.anchor import select_middle, composite_selection, plans

        # Use the same ground-level body-center prior as the published ego.
        # The common origin translation does not change travelled distance.
        body_samples = []
        for t in np.arange(round(duration * 8) + 1, dtype=float) / 8:
            pose = motion.pose(float(t))
            body = pose[:3, 3] + np.einsum("ij,j->i", pose[:3, :3], body_offset)
            body_samples.append({"t": float(t), "position": body.tolist()})
        if composite:
            distance_selection = composite_selection(
                {"samples": body_samples},
                meta,
                motion.offsets,
                motion.start,
                selected,
                reserved_ticks=cfg.get("anchor_reserved_ticks", []),
            )
        else:
            anchor_selection = select_middle(
                {"samples": body_samples},
                meta,
                motion.offsets,
                motion.start,
                reserved_ticks=cfg.get("anchor_reserved_ticks", []),
            )
    camera_plans = (
        plans(anchor_selection, round(duration * 8))
        if anchor_selection is not None
        else {c: {"context_ticks": selected, "target_ticks": []} for c in CAMERAS}
    )
    selected = sorted({tick for plan in camera_plans.values() for tick in plan["context_ticks"]})
    # Keep temporal R9's public rig/calibration exactly as before. Rectification
    # additionally produces only the second bank's new actual middle frames.
    rectification_plans = copy.deepcopy(camera_plans)
    if composite:
        distance_plans = plans(distance_selection, round(duration * 8))
        for name in CAMERAS:
            rectification_plans[name]["context_ticks"] = sorted(
                set(camera_plans[name]["context_ticks"] + distance_plans[name]["context_ticks"])
            )
    archive = work / "calibrated"
    fresh(archive)
    reconstruction = pycolmap.Reconstruction(cfg["lenses"])
    lenses = load_lenses(reconstruction)
    mounts = mounting_poses(Path(cfg["mounts"]))
    with ThreadPoolExecutor(max_workers=3) as pool:
        all_cameras = dict(
            f.result()
            for f in [
                pool.submit(
                    camera_frames,
                    c,
                    meta["cameras"][c],
                    lenses[c],
                    mounts[c],
                    motion,
                    rectification_plans[c],
                    sequence,
                    archive,
                )
                for c in CAMERAS
            ]
        )
    cameras = camera_bank(all_cameras, camera_plans)
    rig = {
        "event": event["id"],
        "segment": segment["id"],
        "width": 640,
        "height": 416,
        "context_ticks": selected,
        "target_ticks": [],
        "tick_hz": 8,
        "cameras": cameras,
        "motion": {**motion.diagnostics(duration), "motion_source": motion_source},
    }
    save(archive / "rig.json", rig)
    observed = calibration(rig)
    save(work / "photo-calibration.json", observed)
    # Unlike source photographs, these are virtual synchronized render poses.
    # Evaluate the actual integrated telemetry directly; do not retime images.
    rendered = copy.deepcopy(observed)
    times = np.arange(round(duration * 8) + 1, dtype=float) / 8
    origin = np.asarray(observed["world_origin"])
    for name, camera in rendered["cameras"].items():
        rows = []
        for i, t in enumerate(times):
            pose = motion.pose(float(t)) @ mounts[name]
            pose[:3, 3] -= origin
            rows.append({"t": float(t), "tick": i, "c2w": pose.tolist(), "virtual": True})
        camera["frames"] = rows
    rendered.update(
        duration_seconds=duration,
        render_sample_hz=8,
        camera_time_basis="Virtual synchronized poses from this upload's integrated Tesla telemetry (or verified stationary pose), not source image exposure times",
        actual_photo_calibration_preserved=True,
    )
    save(work / "render-calibration.json", rendered)
    ego = work / "ego"
    if ego.exists():
        shutil.rmtree(ego)
    export_ego(work / "render-calibration.json", Path(cfg["ego_asset"]), ego, body_offset=body_offset)
    outputs = [
        archive / "rig.json",
        sequence / "sequence.json",
        work / "photo-calibration.json",
        work / "render-calibration.json",
        ego / "actor.json",
        ego / "receipt.json",
    ]
    views, source_outputs = source_views(
        observed, meta, camera_plans, archive, request["input_sha256"], witnessed=anchor_selection is not None
    )
    outputs.extend(source_outputs)
    raw = {
        "schema_version": 1,
        "fingerprint": fingerprint,
        "duration_seconds": duration,
        "offset_seconds": offset,
        "coordinate_frame": "Rig metres: X forward, Y left, Z up; one shared optical-center translation",
        "world_origin": observed["world_origin"],
        "motion": rig["motion"],
        "views": views,
        "render_calibration_path": str((work / "render-calibration.json").resolve()),
        "photo_calibration_path": str((work / "photo-calibration.json").resolve()),
        "ego_actor_path": str((ego / "actor.json").resolve()),
        "ego_asset_path": cfg["ego_asset"],
        "input_sha256": request["input_sha256"],
        "warnings": [
            "This pilot animates the recording Tesla. Other traffic and people are removed from the static street; their trajectories are not reconstructed.",
            "Camera calibration and the Tesla body registration are approximate and specific to this physical six-camera setup.",
            "Generated street surfaces are plausible completions; novel viewpoints can still contain soft or distorted geometry.",
        ],
    }
    if anchor_selection is not None:
        from rig_pipeline.processing.anchor import bind_witnesses

        raw["anchor_selection"] = bind_witnesses(anchor_selection, views)
        save(work / "anchor-selection.json", raw["anchor_selection"])
        outputs.append(work / "anchor-selection.json")
    if composite:
        from rig_pipeline.processing.anchor import bind_witnesses, composite_plan

        distance_work = work / "distance-anchor"
        fresh(distance_work)
        distance_rig = copy.deepcopy(rig)
        distance_rig["cameras"] = camera_bank(all_cameras, distance_plans)
        distance_rig["context_ticks"] = sorted(
            {tick for plan in distance_plans.values() for tick in plan["context_ticks"]}
        )
        distance_observed = calibration(distance_rig)
        if distance_observed["world_origin"] != observed["world_origin"]:
            raise ValueError("Distance calibration changed the temporal bank physical origin.")
        distance = copy.deepcopy(raw)
        distance["views"], extra_outputs = source_views(
            distance_observed, meta, distance_plans, archive, request["input_sha256"], witnessed=True
        )
        outputs.extend(extra_outputs)
        distance["photo_calibration_path"] = str((distance_work / "photo-calibration.json").resolve())
        distance["anchor_selection"] = bind_witnesses(distance_selection, distance["views"])
        raw["distance_anchor_plan"] = composite_plan(raw, distance)
        raw["distance_anchor_manifest_path"] = str((distance_work / "prepared.json").resolve())
        for name, value in [
            ("rig.json", distance_rig),
            ("photo-calibration.json", distance_observed),
            ("anchor-selection.json", distance["anchor_selection"]),
            ("unmasked.json", distance),
        ]:
            save(distance_work / name, value)
            outputs.append(distance_work / name)
    save(work / "unmasked.json", raw)
    outputs.append(work / "unmasked.json")
    receipt(stage, fingerprint, outputs, start, views=len(views), motion=rig["motion"])


def masks(request):
    # Separate subprocess from prepare(): importing this module never imports COLMAP.
    import cv2
    import numpy as np
    import torch
    import trimesh
    from PIL import Image
    from torchvision.transforms.functional import to_tensor
    from rig_pipeline.reconstruction.drive_replay.perception import vehicle_model
    from rig_pipeline.processing.masking import ego_body_mask, static_keep_mask, atlas_known_fraction

    start = time.monotonic()
    work, cfg = Path(request["work"]), request["configuration"]
    stage = work / "masks-stage.json"
    if cached(stage, request["fingerprint"]):
        return
    torch.set_num_threads(4)
    cv2.setNumThreads(1)
    detector = vehicle_model("cpu")
    data = json.loads((work / "unmasked.json").read_text())
    from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE
    from rig_pipeline.processing.anchor import composite_plan, source_identity, explicit_context_indices

    banks = [(work, data)]
    if cfg.get("street_recipe") == COMPOSITE_STREET_RECIPE:
        distance_work = work / "distance-anchor"
        if data.get("distance_anchor_manifest_path") != str((distance_work / "prepared.json").resolve()):
            raise ValueError("Composite preparation is missing its job-local distance manifest.")
        distance = json.loads((distance_work / "unmasked.json").read_text())
        if data.get("distance_anchor_plan") != composite_plan(data, distance):
            raise ValueError("Composite source-bank reuse plan changed before masking.")
        banks.append((distance_work, distance))
    photo = json.loads(Path(data["photo_calibration_path"]).read_text())
    scene = trimesh.load(cfg["ego_asset"], force="scene")
    body_masks = {}
    for name, camera in photo["cameras"].items():
        body_masks[name] = ego_body_mask(scene, np.asarray(camera["mount"]), np.asarray(camera["K"]), 640, 416)
        if float(body_masks[name].mean()) > 0.6:
            raise ValueError(
                f"Ego body prior covers too much of {name}; camera calibration or vehicle registration needs review"
            )
    destination = work / "masks"
    fresh(destination)
    outputs, inventories, reused_masks, mask_paths = [], {}, {}, {}
    with torch.inference_mode():
        for bank_work, bank in banks:
            inventory = inventories[str(bank_work)] = []
            for i, view in enumerate(bank["views"]):
                if digest(view["image_path"]) != view["image_sha256"]:
                    raise ValueError("A source image changed before masking.")
                key = (source_identity(view), digest(view["valid_mask_path"]))
                if key not in reused_masks:
                    image = Image.open(view["image_path"]).convert("RGB")
                    predicted = detector([to_tensor(image)])[0]
                    valid = np.asarray(Image.open(view["valid_mask_path"]).convert("L")) >= 128
                    keep, detail = static_keep_mask(valid, body_masks[view["camera"]], predicted)
                    path = destination / (view["id"] + "-keep.png")
                    if path in mask_paths:
                        raise ValueError("Different source exposures reused one mask output identifier.")
                    mask_paths[path] = key
                    Image.fromarray(keep.astype("uint8") * 255).save(path)
                    cropped_known = atlas_known_fraction(keep)
                    metadata = dict(
                        keep_mask_path=str(path.resolve()),
                        keep_mask_sha256=digest(path),
                        known_fraction=float(keep.mean()),
                        atlas_known_fraction=cropped_known,
                    )
                    detail = {
                        **detail,
                        "known_fraction": float(keep.mean()),
                        "atlas_known_fraction": cropped_known,
                        "ego_body_fraction": float(body_masks[view["camera"]].mean()),
                    }
                    reused_masks[key] = metadata, detail
                    outputs.append(path)
                    print(f"Masked {i + 1}/{len(bank['views'])}: {view['id']}", flush=True)
                metadata, detail = reused_masks[key]
                view.update(metadata)
                inventory.append({"id": view["id"], **detail})
    policy = {
        "classes": ["person", "bicycle", "car", "motorcycle", "bus", "train", "truck"],
        "detector": "torchvision MaskRCNN ResNet50 FPN V2 COCO_V1, score>=0.35, mask>=0.5",
        "silhouette_dilation_width_fraction": 97 / 1280,
        "bbox_side_margin_width_fraction": 55 / 1280,
        "bbox_above_margin_height_fraction": 35 / 720,
        "bbox_shadow_below_margin_height_fraction": 115 / 720,
        "ego_mask": "Projected opaque exterior triangles of the calibrated common Tesla asset, excluding glazing/interior, dilated 7 pixels; approximate physical registration",
        "keep_semantics": "White preserves valid static image evidence; black is filled by WorldLabs. No image pixels are prefilled.",
        "scope": "All detected people and vehicles, including parked vehicles; no claim these are all moving",
    }
    if len(banks) == 2:
        data["distance_anchor_plan"] = composite_plan(data, distance, masked=True)
    # An entire source view can be blocked by a passing truck. Sending an
    # all-black keep mask would manufacture a wholly unconditioned photograph.
    # Preserve the rejection and use the other real exposures of that camera.
    for bank_work, bank in banks:
        bank["mask_policy"] = policy
        bank["rejected_views"] = [
            dict(
                v,
                rejection_reason="Less than0.5% static image support after automatic masking and the actual Atlas16:9center crop",
            )
            for v in bank["views"]
            if v["atlas_known_fraction"] < 0.005
        ]
        bank["views"] = [v for v in bank["views"] if v["atlas_known_fraction"] >= 0.005]
        if len(bank["views"]) < 6 or {v["camera"] for v in bank["views"]} != set(photo["cameras"]):
            raise ValueError(
                "Not enough visible static street evidence across all six cameras after removing people and vehicles"
            )
        if bank is not data:
            explicit_context_indices(bank["views"], bank["anchor_selection"])
        if bank["rejected_views"]:
            bank["warnings"].append(
                f"{len(bank['rejected_views'])} conditioning views were fully occluded or had too little static evidence and were omitted; all six camera roles still contribute."
            )
        save(bank_work / "mask-inventory.json", {"policy": policy, "views": inventories[str(bank_work)]})
        save(bank_work / "prepared.json", bank)
        outputs.extend([bank_work / "mask-inventory.json", bank_work / "prepared.json"])
    receipt(
        stage,
        request["fingerprint"],
        outputs,
        start,
        views=sum(len(rows) for rows in inventories.values()),
        unique_source_masks=len(reused_masks),
        policy=policy,
    )


def publish(request):
    import numpy as np
    from rig_pipeline.reconstruction.generative_street.publish_moving import publish as publish_replay

    start = time.monotonic()
    work, cfg = Path(request["work"]), request["configuration"]
    prepared = Path(request["prepared_manifest"])
    data = json.loads(prepared.read_text())
    ply = Path(request["world"]["ply_path"])
    traffic_path = Path(request["traffic_manifest"]) if request.get("traffic_manifest") else None
    traffic = json.loads(traffic_path.read_text()) if traffic_path else {"actors": [], "warnings": []}
    warnings = [
        w for w in data["warnings"] if not (traffic_path and w.startswith("This pilot animates the recording Tesla."))
    ] + traffic["warnings"]
    variants = request["world"].get("variants", [])
    street_name = (
        "Initial street"
        if request["world"].get("is_preview") or request["world"].get("quality") == "fast"
        else "Completed street"
    )
    if cfg.get("street_recipe") == "chisel-exposure-handover-v4":
        street_name = "Standard"
    dependent_hashes = [digest(Path(a["file"])) for a in traffic["actors"]] + [
        digest(Path(v["ply_path"])) for v in variants
    ]
    fingerprint = hashlib.sha256(
        (
            digest(prepared)
            + digest(ply)
            + digest(Path(cfg["ego_asset"]))
            + digest(Path(__file__))
            + (digest(traffic_path) if traffic_path else "")
            + street_name
            + json.dumps(variants, sort_keys=True)
            + "".join(dependent_hashes)
        ).encode()
    ).hexdigest()
    stage = work / "publish-stage.json"
    if cached(stage, fingerprint):
        return
    artifacts = Path(request.get("artifacts") or Path(request["job_dir"]) / "artifacts")
    artifacts.mkdir(parents=True, exist_ok=True)
    actor = json.loads(Path(data["ego_actor_path"]).read_text())
    credits = work / "publication-credits.md"
    credit_text = Path(cfg["credits"]).read_text()
    if traffic_path:
        credit_text += "\n\n" + (Path(cfg["traffic_assets"]) / "CREDITS.md").read_text()
    credits.write_text(credit_text)
    calibration = json.loads(Path(data["render_calibration_path"]).read_text())
    eye, target = np.array([-7.5, -0.25, 3.2]), np.array([0.0, 0.0, 0.72])
    forward = target - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 0, 1])
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    pose = np.eye(4)
    pose[:3, :3] = np.stack([right, down, forward], 1)
    pose[:3, 3] = eye
    manifest = {
        "title": "Your Tesla drive",
        "duration": data["duration_seconds"],
        "start": 0,
        "width": 640,
        "height": 416,
        "background": "#101820",
        "cameras": calibration["cameras"],
        "worlds": [{"id": "worldlabs", "name": street_name, "kind": "splat", "file": str(ply.resolve())}]
        + [
            {"id": v["id"], "name": v["name"], "kind": "splat", "file": str(Path(v["ply_path"]).resolve())}
            for v in variants
            if v["id"] != "worldlabs"
        ],
        "defaultWorld": "worldlabs",
        "actors": [actor] + traffic["actors"],
        "egoActor": "ego-tesla",
        "followActor": "ego-tesla",
        "followLabel": "Drive with your Tesla",
        "initialView": "follow",
        "autoplay": True,
        "loop": True,
        "views": [
            {
                "name": "Behind your Tesla",
                "c2w": pose.tolist(),
                "anchorActor": "ego-tesla",
                "fov": 65,
                "focusDistance": float(np.linalg.norm(target - eye)),
            }
        ],
        "creditsFile": str(credits),
        "lighting": {
            "skyColor": "#aab5bf",
            "groundColor": "#3e3a32",
            "ambientIntensity": 1.2,
            "sunColor": "#eee7d7",
            "sunIntensity": 1.0,
            "sunPosition": [-20, -15, 35],
        },
    }
    save(work / "replay-manifest.json", manifest)
    staged = work / "published-replay"
    if staged.exists():
        shutil.rmtree(staged)
    publish_replay(work / "replay-manifest.json", staged, Path(cfg["project_root"]), Path(cfg["vendor"]))
    destination = artifacts / "replay"
    if destination.exists():
        shutil.rmtree(destination)
    # Dereference assets into the job artifact directory. The API must never
    # serve a path into provider state, raw uploads, or credential storage.
    shutil.copytree(staged, destination, symlinks=False)
    capture = Path(__file__).with_name("capture.html")
    shutil.copy2(capture, destination / "capture.html")
    shutil.copy2(Path(__file__).with_name("capture.js"), destination / "capture.js")
    shutil.copy2(credits, artifacts / "CREDITS.md")
    save(
        artifacts / "processing.json",
        {
            "input_sha256": data["input_sha256"],
            "duration_seconds": data["duration_seconds"],
            "motion": data["motion"],
            "world_sha256": digest(ply),
            "ego_asset_sha256": digest(Path(cfg["ego_asset"])),
            "warnings": warnings,
            "static_field": "Generated solely for this uploaded job",
            "moving_actors": [a["id"] for a in manifest["actors"]],
            "traffic_actor_count": len(traffic["actors"]),
            "traffic_seconds": traffic.get("seconds"),
            "traffic_manifest_sha256": digest(traffic_path) if traffic_path else None,
            "actor_sha256": {a["id"]: digest(Path(a["file"])) for a in manifest["actors"]},
        },
    )
    outputs = [p for p in destination.rglob("*") if p.is_file()] + [
        artifacts / "CREDITS.md",
        artifacts / "processing.json",
    ]
    assert all(not p.is_symlink() and p.resolve().is_relative_to(artifacts.resolve()) for p in outputs)
    receipt(stage, fingerprint, outputs, start)


def render(request):
    import functools
    import http.server
    import threading

    start = time.monotonic()
    work, cfg = Path(request["work"]), request["configuration"]
    artifacts = Path(request.get("artifacts") or Path(request["job_dir"]) / "artifacts")
    replay = artifacts / "replay"
    assets = json.loads((replay / "worlds.json").read_text())
    asset_hashes = "".join(digest(replay / a["file"]) for a in assets["actors"] + assets["worlds"])
    fingerprint = hashlib.sha256(
        (
            digest(replay / "worlds.json")
            + asset_hashes
            + digest(Path(__file__).with_name("capture.js"))
            + digest(Path(__file__).with_name("capture.mjs"))
            + json.dumps(cfg, sort_keys=True)
        ).encode()
    ).hexdigest()
    stage = work / "render-stage.json"
    if cached(stage, fingerprint):
        return

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    handler = functools.partial(QuietHandler, directory=str(replay))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    spec = {
        "url": f"http://127.0.0.1:{server.server_port}/capture.html",
        "chrome": cfg["chrome"],
        "output": str(artifacts / "tesla-driving-world.mp4"),
        "poster": str(artifacts / "poster.jpg"),
        "receipt": str(artifacts / "render.json"),
        "profile": str(work / "chrome-profile"),
        "width": cfg["render_width"],
        "height": cfg["render_height"],
        "fps": cfg["render_fps"],
        "duration": json.loads((replay / "worlds.json").read_text())["duration"],
    }
    save(work / "capture-request.json", spec)
    try:
        subprocess.run(
            [cfg["node"], str(Path(__file__).with_name("capture.mjs")), str(work / "capture-request.json")],
            check=True,
            timeout=1800,
        )
    finally:
        server.shutdown()
        server.server_close()
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-v", "error", "-i", spec["output"], "-f", "null", "-"], check=True, timeout=180
    )
    receipt(
        stage,
        fingerprint,
        [Path(spec[k]) for k in ["output", "poster", "receipt"]],
        start,
        full_video_decode_verified=True,
    )


def traffic_geometry(request):
    from rig_pipeline.processing.traffic import geometry

    geometry(request)


def traffic(request):
    from rig_pipeline.processing.traffic import run

    run(request)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "masks", "publish", "render", "traffic_geometry", "traffic"])
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    globals()[args.stage](json.loads(args.request.read_text()))
