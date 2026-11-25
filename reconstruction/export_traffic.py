"""Build time-indexed vehicle surfaces from observed instance tracks and the local road."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
from traffic.associate import group_tracks
from traffic.export import write_track
from traffic.observations import collect_observations
from traffic.scene import Scene, fit_road
from traffic.surfaces import depth_sources
from traffic.trajectory import MAX_GAP


def export_traffic(sequence, image_tracks, output):
    source = json.loads(image_tracks.read_text())
    world = json.loads((sequence / "world-preview/manifest.json").read_text())
    provenance = json.loads((sequence / "sequence.json").read_text())
    calibration = json.loads((sequence / "rig-opencv/report.json").read_text())
    expected_origin = provenance["origin_unix_seconds"] + calibration["window_seconds"][0]
    if (
        source["source_segment"] != provenance["segment_id"]
        or abs(source["origin_unix_seconds"] - expected_origin) > 0.001
    ):
        raise ValueError("Track and scene time origins differ")
    if source["sample_rate"] != 8:
        raise ValueError("Expected source sampled at 8 Hz")
    depth = depth_sources(
        sequence, world, json.loads((sequence / "depth-preview/manifest.json").read_text())
    )
    scene = Scene(sequence, sequence / "rig-opencv/model")
    normal, offset, height, road = fit_road(scene.road_landmarks(), scene.poses["front"][-1])
    sources, rejected = collect_observations(
        source, image_tracks.parent, scene, (normal, offset, height)
    )
    groups, associations = group_tracks(sources, height)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        destination = Path(temporary) / "tracks"
        shapes = destination / "shapes"
        shapes.mkdir(parents=True)
        tracks, skipped, ious, displacement, held_contacts = [], Counter(), [], [], []
        for index, group in enumerate(groups):
            track, reason, diagnostic = write_track(
                index, group, sources, scene, height, depth, shapes, normal
            )
            if track is None:
                skipped[reason] += 1
                continue
            tracks.append(track)
            ious.extend(diagnostic["reprojection_ious"])
            held_contacts.extend(diagnostic["held_contact_errors"])
            displacement.extend(diagnostic["smoothing_displacement_camera_heights"])
        if not tracks:
            raise ValueError("No supported vehicle tracks")
        manifest = {
            "schema_version": 1,
            "sample_rate": 8,
            "duration_seconds": world["duration_seconds"],
            "max_interpolation_gap_seconds": MAX_GAP,
            "coordinate_frame": "world-preview",
            "calibration": "alignment-002/rig-opencv/model",
            "tracks": tracks,
            "source_sequence": source["source_segment"],
            "origin_unix_seconds": expected_origin,
            "representation": "A persistent observed surface or multi-view silhouette hull follows each supported vehicle contact trajectory. Uncolored parts of inferred hulls are dark grey.",
            "cross_camera_matches": associations,
            "road": road,
            "depth_scale": "arbitrary",
        }
        metrics = {
            "image_tracks": source["statistics"]["tracks"],
            "supported_image_tracks": len(sources),
            "accepted_3d_tracks": len(tracks),
            "rendered_samples": sum(len(tr["samples"]) for tr in tracks),
            "multiple_camera_tracks": sum(len(t["cameras"]) > 1 for t in tracks),
            "representations": dict(Counter(t["representation"] for t in tracks)),
            "road": road,
            "rejected_observations": rejected,
            "skipped_groups": dict(skipped),
            "median_projected_bbox_iou": float(np.median(ious)),
            "p10_projected_bbox_iou": float(np.quantile(ious, 0.1)),
            "p90_smoothing_shift_camera_heights": float(np.quantile(displacement, 0.9)),
        }
        metrics["held_contact_count"] = len(held_contacts)
        if held_contacts:
            metrics["median_held_contact_error_camera_heights"] = float(
                np.median(held_contacts) / height
            )
            metrics["p90_held_contact_error_camera_heights"] = float(
                np.quantile(held_contacts, 0.9) / height
            )
        scale_path = sequence / "rig-opencv-telemetry-scale.json"
        if scale_path.exists():
            scale = json.loads(scale_path.read_text())
            meters_per_display_unit = scale["meters_per_model_unit"] / 10
            manifest["scale"] = {
                "meters_per_display_unit": meters_per_display_unit,
                "source": scale_path.name,
            }
            if held_contacts:
                metrics["median_held_contact_error_meters"] = float(
                    np.median(held_contacts) * meters_per_display_unit
                )
                metrics["p90_held_contact_error_meters"] = float(
                    np.quantile(held_contacts, 0.9) * meters_per_display_unit
                )
        (destination / "manifest.json").write_text(
            json.dumps(manifest, separators=(",", ":"), allow_nan=False) + "\n"
        )
        (destination / "quality.json").write_text(
            json.dumps(metrics, indent=2, allow_nan=False) + "\n"
        )
        destination.rename(output)
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sequence", type=Path)
    parser.add_argument("tracks", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(export_traffic(args.sequence, args.tracks, args.output), indent=2))
