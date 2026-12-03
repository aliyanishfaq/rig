"""Match one persistent local field to its own conditioning-camera exposure."""

from __future__ import annotations

import time
from pathlib import Path

from .client import AtlasError, digest, read, save


def match_source_exposure(result, manifest, policy, output):
    """A single bounded RGB gain; no changes to geometry, motion or opacity.

    Only the actual training photos supplied for this local anchor are used.
    A weak/contradictory exposure fit leaves the original field untouched.
    """
    from ..processing import configuration
    from rig_pipeline.reconstruction.generative_street.source_quality import evaluate
    from rig_pipeline.reconstruction.generative_street.field_appearance import correct

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    selected = [manifest["views"][i] for i in policy["context_indices"]]
    if any(v.get("split") != "train" for v in selected):
        raise AtlasError("Exposure matching must use conditioning photographs only.")
    for view in selected:
        if (
            digest(view["image_path"]) != view["image_sha256"]
            or digest(view["keep_mask_path"]) != view["keep_mask_sha256"]
        ):
            raise AtlasError("An exposure conditioning photograph or mask changed.")
    evidence = {**manifest, "views": selected}
    identity = {
        "source_sha256": digest(result["ply_path"]),
        "views": selected,
        "policy": "shared-rgb-0.5-2.0-static-mask-erode5-v1",
    }
    identity_path = output / "identity.json"
    if identity_path.exists() and read(identity_path) != identity:
        raise AtlasError("Exposure inputs changed. Use a new job.")
    save(identity_path, identity)
    receipt_path = output / "receipt.json"
    if receipt_path.exists():
        receipt = read(receipt_path)
        path = Path(receipt["selected_path"])
        if not path.is_file() or digest(path) != receipt["selected_sha256"]:
            raise AtlasError("The source-matched street changed.")
        return {**result, "ply_path": path, "receipt": receipt_path}
    started = time.monotonic()
    if len(selected) < 4:
        gain, accepted, reason = [1.0, 1.0, 1.0], False, "Too few conditioning cameras for a shared exposure fit."
    else:
        cfg = configuration()
        prepared = output / "conditioning.json"
        save(prepared, evidence)
        replay = output / "diagnostic-manifest.json"
        actor = read(manifest["ego_actor_path"])
        save(
            replay,
            {
                "title": "Private exposure fit",
                "duration": manifest["duration_seconds"],
                "start": 0,
                "width": 640,
                "height": 416,
                "background": "#101820",
                "cameras": read(manifest["render_calibration_path"])["cameras"],
                "worlds": [
                    {
                        "id": "local",
                        "name": "Local field",
                        "kind": "splat",
                        "file": str(Path(result["ply_path"]).resolve()),
                    }
                ],
                "defaultWorld": "local",
                "actors": [actor],
                "egoActor": actor["id"],
                "followActor": actor["id"],
                "views": [{"name": "Source camera", "c2w": selected[0]["c2w"], "fov": 65}],
                "creditsFile": cfg["credits"],
            },
        )
        scores_path = output / "score/scores.json"
        score = None
        if not scores_path.exists():
            # A process may have stopped during diagnostic rendering. Only its
            # private incomplete render is rebuilt; model outputs are retained.
            import shutil

            if scores_path.parent.exists():
                shutil.rmtree(scores_path.parent)
            try:
                evaluate(prepared, replay, scores_path.parent, world_ids=["local"])
            except ValueError as error:
                if str(error) != "No retained static camera evidence remains":
                    raise
                score = {"mae": 1.0, "shared_gain_mae": 1.0, "shared_rgb_gain": [1.0, 1.0, 1.0], "views": []}
        if score is None:
            score = read(scores_path)["worlds"]["local"]
        gain = score["shared_rgb_gain"]
        improved_views = sum(v["shared_gain_mae"] <= v["mae"] for v in score["views"])
        accepted = (
            len(score["views"]) >= 4
            and score["shared_gain_mae"] <= 0.95 * score["mae"]
            and improved_views >= 0.75 * len(score["views"])
        )
        reason = (
            "Shared exposure reduces static error by at least5% and improves at least75% of cameras."
            if accepted
            else "A consistent shared exposure improvement was not established."
        )
        if accepted and not (output / "corrected/receipt.json").exists():
            import shutil

            if (output / "corrected").exists():
                shutil.rmtree(output / "corrected")
            correct(result["ply_path"], scores_path, "local", output / "corrected")
    selected_path = (output / "corrected/street.ply" if accepted else Path(result["ply_path"])).resolve()
    save(
        receipt_path,
        {
            "accepted": accepted,
            "shared_rgb_gain": gain,
            "reason": reason,
            "source_sha256": identity["source_sha256"],
            "selected_path": str(selected_path.resolve()),
            "selected_sha256": digest(selected_path),
            "seconds": time.monotonic() - started,
            "preserved": "All geometry, opacity, Gaussian count and covariance unchanged; one RGB transform for every view/time.",
        },
    )
    return {**result, "ply_path": selected_path, "receipt": receipt_path}
