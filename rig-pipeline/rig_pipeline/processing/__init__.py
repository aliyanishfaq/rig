"""Upload-derived preparation, publication and deterministic local rendering.

The numerical workers use the configured geometry interpreter. COLMAP and
PyTorch deliberately run in separate subprocesses on macOS.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
import re

CAMERAS = ("front", "back", "left_pillar", "right_pillar", "left_repeater", "right_repeater")
HERE = Path(__file__).resolve().parent


def _save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False, default=str) + "\n")
    temporary.replace(path)


def _sha(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def configuration(options=None):
    options = options or {}
    project = Path(options.get("project_root") or os.environ.get("RIG_PROJECT_ROOT") or HERE.parents[2]).resolve()
    common = project / "data/assets/pipeline"

    def chosen(key, env, default):
        path = Path(options.get(key) or os.environ.get(env) or default).expanduser()
        # Resolving a venv Python symlink loses its pyvenv.cfg and dependencies.
        return str(path.absolute() if key == "python" else path.resolve())

    chrome = options.get("chrome") or os.environ.get("RIG_PIPELINE_CHROME")
    if not chrome:
        shells = list(
            (Path.home() / "Library/Caches/ms-playwright").glob(
                "chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell"
            )
        )
        chrome = (
            max(shells, key=lambda p: p.stat().st_mtime)
            if shells
            else "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        )
    result = {
        "project_root": str(project),
        "python": chosen("python", "RIG_PIPELINE_PYTHON", project / "data/tools/reconstruction-venv/bin/python"),
        "lenses": chosen(
            "lenses", "RIG_PIPELINE_LENSES", project / "data/reconstruction/alignment-002/rig-opencv/model"
        ),
        "mounts": chosen(
            "mounts", "RIG_PIPELINE_MOUNTS", project / "data/reconstruction/photometric-001/training-input/cameras.json"
        ),
        "ego_asset": chosen("ego_asset", "RIG_PIPELINE_EGO_ASSET", common / "tesla-model3-highland.glb"),
        "credits": chosen("credits", "RIG_PIPELINE_CREDITS", common / "CREDITS.md"),
        "vendor": chosen("vendor", "RIG_PIPELINE_VENDOR", common / "vendor"),
        "traffic_assets": chosen("traffic_assets", "RIG_PIPELINE_TRAFFIC_ASSETS", common / "traffic"),
        "chrome": str(Path(chrome).expanduser().resolve()),
        "node": options.get("node") or os.environ.get("RIG_PIPELINE_NODE") or shutil.which("node") or "node",
        "duration_seconds": float(options.get("duration_seconds", 24)),
        "offset_seconds": float(options.get("offset_seconds", 4)),
        "render_width": int(options.get("render_width", 1280)),
        "render_height": int(options.get("render_height", 720)),
        "render_fps": int(options.get("render_fps", 24)),
    }
    from ..recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE

    if options.get("street_recipe") == COMPOSITE_STREET_RECIPE:
        result["street_recipe"] = options["street_recipe"]
        # Internal evaluation exclusions, not a new public upload form. Normal
        # uploads have no automatically invented 6s/18s holdout convention.
        result["anchor_reserved_ticks"] = list(options.get("anchor_reserved_ticks", []))
    if options.get("street_recipe") == EXPOSURE_STREET_RECIPE:
        result["street_recipe"] = EXPOSURE_STREET_RECIPE
    return result


def preflight(options=None):
    """Cheap dependency checks; no credentials or heavy model imports."""
    cfg = configuration(options)
    checks = []
    for name, key in [
        ("Geometry Python", "python"),
        ("Six-camera lens calibration", "lenses"),
        ("Fixed camera mounts", "mounts"),
        ("Licensed Tesla asset", "ego_asset"),
        ("Vehicle credits", "credits"),
        ("Offline renderer libraries", "vendor"),
        ("Complete traffic asset library", "traffic_assets"),
        ("Headless Chromium", "chrome"),
    ]:
        path = Path(cfg[key])
        ok = path.exists()
        if key == "vendor":
            ok = all((path / n).is_file() for n in ["three.module.js", "three.core.js", "spark.module.js"])
        if key == "traffic_assets":
            ok = all(
                (path / n).is_file()
                for n in [
                    "family-sedan-normalized.glb",
                    "suv-normalized.glb",
                    "delivery-van-normalized.glb",
                    "pickup-truck-normalized.glb",
                    "hatchback-normalized.glb",
                    "family-minivan-normalized.glb",
                    "CREDITS.md",
                ]
            )
        checks.append({"name": name, "ok": ok, "detail": str(path)})
    for binary in ["ffmpeg", "ffprobe", str(cfg["node"])]:
        location = shutil.which(binary)
        checks.append({"name": Path(binary).name, "ok": bool(location), "detail": location or "Executable not found"})
    addons = Path(cfg["project_root"]) / "viewer/node_modules/three/examples/jsm"
    for relative in ["loaders/GLTFLoader.js", "utils/BufferGeometryUtils.js"]:
        checks.append({"name": relative, "ok": (addons / relative).is_file(), "detail": str(addons / relative)})
    classifier = (
        Path(cfg["project_root"])
        / "data/models/huggingface/hub/models--google--siglip-base-patch16-224/snapshots/7fd15f0689c79d79e38b1c2e2e2370a7bf2761ed"
    )
    checks.append(
        {
            "name": "Pinned traffic body classifier",
            "ok": all(
                (classifier / n).is_file()
                for n in ["model.safetensors", "config.json", "spiece.model", "preprocessor_config.json"]
            ),
            "detail": str(classifier),
        }
    )
    if Path(cfg["python"]).is_file():
        try:
            result = subprocess.run(
                [
                    cfg["python"],
                    "-c",
                    "import importlib.util,json;print(json.dumps({n:importlib.util.find_spec(n) is not None for n in ['numpy','scipy','cv2','PIL','pycolmap','torch','torchvision','trimesh','transformers','sentencepiece']}))",
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            modules = json.loads(result.stdout) if result.returncode == 0 else {}
            for name, available in modules.items():
                checks.append({"name": name, "ok": available, "detail": "Configured geometry interpreter"})
            if not modules:
                checks.append(
                    {"name": "Geometry imports", "ok": False, "detail": "Could not inspect configured interpreter"}
                )
        except (OSError, subprocess.SubprocessError, ValueError):
            checks.append(
                {"name": "Geometry imports", "ok": False, "detail": "Could not inspect configured interpreter"}
            )
    return checks


def _worker(stage, request, cfg, emit, cancel_event=None):
    work = Path(request["work"])
    request_path = work / (stage + "-request.json")
    _save(request_path, request)
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(Path(cfg["project_root"]) / "reconstruction"), str(HERE.parents[1])])
    env["TORCH_HOME"] = str(Path(cfg["project_root"]) / "data/models/torch")
    env["HF_HOME"] = str(Path(cfg["project_root"]) / "data/models/huggingface")
    log = work / (stage + ".log")
    start = time.monotonic()
    emit(stage, "running", "Using uploaded footage and this job's saved stages")
    with log.open("a") as stream:
        result = _run_isolated(
            [cfg["python"], str(HERE / "worker.py"), stage, str(request_path)],
            env,
            stream,
            timeout=3600,
            cancel_event=cancel_event,
        )
    if result.returncode:
        # Only reconstruction/capture workers write these logs; no provider credentials.
        tail = log.read_text(errors="replace")[-1800:]
        raise RuntimeError(f"{stage} failed. {tail}")
    emit(stage, "succeeded", f"{time.monotonic() - start:.1f} s")


def _run_isolated(command, env, stream, timeout, grace_seconds=3, cancel_event=None):
    """A stage and its ffmpeg/Chromium children own one new process group."""
    process = subprocess.Popen(command, env=env, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        deadline = time.monotonic() + timeout
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Processing cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                returncode = process.wait(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        _terminate_owned_group(process, grace_seconds)
        raise
    if returncode:
        # A worker can crash or be killed before its own finally blocks run.
        # Its descendants still belong to the session created above.
        _terminate_owned_group(process, grace_seconds)
    return subprocess.CompletedProcess(command, returncode)


def _terminate_owned_group(process, grace_seconds):
    # This group was created by this exact Popen; never target a user's
    # browser or an arbitrary PID from a previous run.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass
    finally:
        # The leader may exit while a grandchild ignores SIGTERM.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=max(1, grace_seconds))


def prepare(job_dir: Path, inputs: dict[str, Path], options: dict, emit) -> Path:
    """Prepare calibrated, masked references and genuine ego motion from six uploads."""
    if set(inputs) != set(CAMERAS):
        raise ValueError("Exactly front, back, left/right pillar and left/right repeater uploads are required")
    cfg = configuration(options)
    duration, offset = cfg["duration_seconds"], cfg["offset_seconds"]
    if not 6 <= duration <= 24 or abs(duration * 4 - round(duration * 4)) > 1e-8:
        raise ValueError("Duration must be 6–24 seconds in quarter-second increments")
    if not 0 <= offset <= 3600:
        raise ValueError("Offset must be finite and nonnegative")
    files = {name: Path(inputs[name]).resolve(strict=True) for name in CAMERAS}
    hashes = {name: _sha(path) for name, path in files.items()}
    if len(set(hashes.values())) != 6:
        raise ValueError("The six camera uploads must contain different video bytes")
    work = Path(job_dir).resolve() / "work/processing"
    work.mkdir(parents=True, exist_ok=True)
    dependencies = {}
    for key in ["lenses", "mounts", "ego_asset"]:
        p = Path(cfg[key])
        if not p.exists():
            raise FileNotFoundError(f"Configured {key}: {p}")
        dependencies[key] = {
            str(q.relative_to(p)) if p.is_dir() else q.name: _sha(q)
            for q in (sorted(p.rglob("*")) if p.is_dir() else [p])
            if q.is_file()
        }
    recipe = {
        "configuration": cfg,
        "inputs": hashes,
        "dependencies": dependencies,
        "implementation": {p.name: _sha(p) for p in sorted(HERE.glob("*.py"))},
    }
    fingerprint = hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()
    previous = work / "recipe.json"
    if previous.exists() and json.loads(previous.read_text())["fingerprint"] != fingerprint:
        raise ValueError("Inputs, calibration or processing recipe changed; start a new job")
    _save(previous, {"fingerprint": fingerprint, **recipe})
    request = {
        "work": str(work),
        "job_dir": str(Path(job_dir).resolve()),
        "inputs": {n: str(p) for n, p in files.items()},
        "input_sha256": hashes,
        "configuration": cfg,
        "fingerprint": fingerprint,
    }
    _worker("prepare", request, cfg, emit)
    _worker("masks", request, cfg, emit)
    manifest = work / "prepared.json"
    if not manifest.is_file():
        raise RuntimeError("Preparation did not produce its manifest")
    from ..recipes import COMPOSITE_STREET_RECIPE

    if cfg.get("street_recipe") == COMPOSITE_STREET_RECIPE:
        primary = json.loads(manifest.read_text())
        distance = work / "distance-anchor" / "prepared.json"
        if (
            primary.get("distance_anchor_manifest_path") != str(distance.resolve())
            or not distance.is_file()
            or not primary.get("distance_anchor_plan", {}).get("masked_source_identities_verified")
        ):
            raise RuntimeError("Composite preparation did not produce its checked masked distance bank")
    return manifest


def publish_and_render(job_dir: Path, prepared_manifest: Path, world: dict, options: dict, emit) -> dict:
    cfg = configuration(options)
    work = Path(job_dir).resolve() / "work/processing"
    publication = options.get("publication_name")
    if publication and not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", publication):
        raise ValueError("Invalid publication name")
    artifacts = Path(job_dir).resolve() / "artifacts"
    if publication:
        work = work / "publications" / publication
        artifacts = artifacts / publication
    work.mkdir(parents=True, exist_ok=True)
    ply = Path(world["ply_path"]).resolve(strict=True)
    request = {
        "work": str(work),
        "job_dir": str(Path(job_dir).resolve()),
        "configuration": cfg,
        "artifacts": str(artifacts),
        "traffic_manifest": str(options["traffic_manifest"]) if options.get("traffic_manifest") else None,
        "prepared_manifest": str(Path(prepared_manifest).resolve()),
        "world": {**world, "ply_path": str(ply)},
    }
    _worker("publish", request, cfg, emit, options.get("cancel_event"))
    if options.get("on_replay_ready") is not None:
        options["on_replay_ready"](artifacts / "replay")
    _worker("render", request, cfg, emit, options.get("cancel_event"))
    manifest = json.loads(Path(prepared_manifest).read_text())
    traffic = json.loads(Path(request["traffic_manifest"]).read_text()) if request["traffic_manifest"] else {}
    warnings = [
        w
        for w in manifest.get("warnings", [])
        if not (request["traffic_manifest"] and w.startswith("This pilot animates the recording Tesla."))
    ] + traffic.get("warnings", [])
    return {
        "video_path": artifacts / "tesla-driving-world.mp4",
        "replay_dir": artifacts / "replay",
        "poster_path": artifacts / "poster.jpg",
        "warnings": warnings,
        "traffic_actor_count": len(traffic.get("actors", [])),
        "moving_actor_count": 1 + len(traffic.get("actors", [])),
        "traffic_seconds": traffic.get("seconds"),
    }


def prepare_traffic(job_dir: Path, prepared_manifest: Path, options: dict, emit) -> Path:
    """Track this upload's measured vehicle exposures without mutating provider inputs."""
    cfg = configuration(options)
    work = Path(job_dir).resolve() / "work/processing"
    work.mkdir(parents=True, exist_ok=True)
    library = Path(cfg["traffic_assets"])
    fingerprint = hashlib.sha256(
        (
            _sha(Path(prepared_manifest))
            + "".join(_sha(p) for p in sorted(HERE.glob("*.py")))
            + "".join(_sha(p) for p in sorted(library.glob("*-normalized.glb")))
        ).encode()
    ).hexdigest()
    request = {
        "work": str(work),
        "job_dir": str(Path(job_dir).resolve()),
        "configuration": cfg,
        "prepared_manifest": str(Path(prepared_manifest).resolve()),
        "fingerprint": fingerprint,
    }
    for stage in ["traffic_geometry", "traffic"]:
        _worker(stage, request, cfg, emit, options.get("cancel_event"))
    return work / "traffic/manifest.json"
