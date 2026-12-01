"""Fixed spatial Gaussian blend in the recorded metric world; no time switching."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from .client import AtlasError, digest, read, save, utc_now


def read_ply(path):
    path = Path(path)
    with path.open("rb") as stream:
        lines = []
        for _ in range(512):
            line = stream.readline()
            if not line or len(line) > 4096:
                raise AtlasError("Unsupported Gaussian PLY header.")
            lines.append(line.decode("ascii").strip())
            if lines[-1] == "end_header":
                break
        else:
            raise AtlasError("Gaussian PLY header is too large.")
        offset = stream.tell()
    if lines[:2] != ["ply", "format binary_little_endian 1.0"]:
        raise AtlasError("Spatial blending requires binary little-endian PLY.")
    vertex_lines = [line for line in lines if line.startswith("element ")]
    if len(vertex_lines) != 1 or not vertex_lines[0].startswith("element vertex "):
        raise AtlasError("Spatial blending supports Gaussian vertex-only PLY.")
    count = int(vertex_lines[0].split()[-1])
    properties = [line.split() for line in lines if line.startswith("property ")]
    if any(len(parts) != 3 or parts[1] != "float" for parts in properties):
        raise AtlasError("Gaussian PLY properties must be scalar float32 values.")
    names = [parts[2] for parts in properties]
    if len(set(names)) != len(names) or not {"x", "y", "z", "opacity"}.issubset(names):
        raise AtlasError("Gaussian PLY lacks unique position and opacity fields.")
    if not 0 < count <= 10000000 or path.stat().st_size != offset + count * len(names) * 4:
        raise AtlasError("Gaussian PLY payload disagrees with its vertex count.")
    return np.memmap(path, dtype="<f4", mode="r", offset=offset, shape=(count, len(names))), names


def route_polyline(actor, *, dimensions=2):
    positions = np.array([sample["position"] for sample in actor["samples"]], dtype=float)
    if len(positions) < 2 or positions.shape[1:] != (3,) or not np.isfinite(positions).all():
        raise AtlasError("Spatial blending needs a finite recorded trajectory.")
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(positions[:, :dimensions], axis=0), axis=1))]
    # Keep corners and real route coordinates, while bounding projection cost.
    chosen = [0]
    for index in range(1, len(positions) - 1):
        if distance[index] - distance[chosen[-1]] >= 2:
            chosen.append(index)
    if distance[-1] > distance[chosen[-1]] + 1e-6:
        chosen.append(len(positions) - 1)
    return positions[chosen, :dimensions], distance[chosen], float(distance[-1])


def projected_route_coordinates(xyz, actor, *, dimensions=2, extend_endpoints=False):
    polyline, distances, length = route_polyline(actor, dimensions=dimensions)
    xyz = np.asarray(xyz, dtype=float)
    if len(polyline) < 2:
        return np.zeros(len(xyz)), np.linalg.norm(xyz[:, :dimensions] - polyline[0], axis=1)
    along, lateral = np.empty(len(xyz)), np.empty(len(xyz))
    for start in range(0, len(xyz), 65536):
        points = xyz[start : start + 65536, :dimensions]
        best = np.full(len(points), np.inf)
        arc = np.zeros(len(points))
        for index in range(len(polyline) - 1):
            vector = polyline[index + 1] - polyline[index]
            squared = float(vector @ vector)
            if squared < 1e-12:
                continue
            t = np.einsum("ni,i->n", points - polyline[index], vector) / squared
            low = -np.inf if extend_endpoints and index == 0 else 0
            high = np.inf if extend_endpoints and index == len(polyline) - 2 else 1
            t = np.clip(t, low, high)
            delta = points - polyline[index] - t[:, None] * vector
            error = np.einsum("ni,ni->n", delta, delta)
            nearer = error < best
            best[nearer] = error[nearer]
            arc[nearer] = distances[index] + t[nearer] * (distances[index + 1] - distances[index])
        along[start : start + len(points)] = arc
        lateral[start : start + len(points)] = np.sqrt(best)
    return along, lateral


def handover_policy(local_camera_policy):
    """Optional v3: retain distant local geometry after one fixed handover.

    The 24m short-route threshold is an explicit experimental prior (twice the
    earlier 12m local core), not a measured coverage bound. Appearance and novel
    view inspection must still decide whether this local field is usable.
    """
    policy = dict(local_camera_policy)
    if "route_length_m" not in policy:
        raise AtlasError("The one-sided handover requires the measured route length.")
    length = float(policy["route_length_m"])
    anchor = float(policy["anchor_arclength_m"])
    if not np.isfinite([anchor, length]).all() or length < 0 or anchor < -1e-6 or anchor > length + 1e-4:
        raise AtlasError("The local anchor must lie on its recorded trajectory.")
    policy.update(
        {
            "blend_policy_version": 3,
            "blend_policy_name": "trajectory_one_sided_handover",
            "handover_interval_arclength_m": [anchor - 12.0, anchor - 6.0],
            "handover_interpolation": "linear",
            "route_length_m": length,
            "short_route_threshold_m": 24.0,
            "full_local_field": length < 24.0,
            "support_basis": (
                "Fixed 3D nearest-trajectory arc handover from anchor minus12m to minus6m, "
                "linear alpha; endpoint tangent extrapolation, no forward cutoff or lateral fade. "
                "Routes shorter than24m use the entire local field. This is an experimental "
                "coverage prior, not an estimated confidence or universal scene selection rule."
            ),
        }
    )
    return policy


def local_weights(xyz, actor, policy):
    xyz = np.asarray(xyz, dtype=float)
    if policy.get("blend_policy_version") == 3:
        if xyz.ndim != 2 or xyz.shape[1] != 3 or not np.isfinite(xyz).all():
            raise AtlasError("Spatial blending requires finite 3D Gaussian centers.")
        if policy["full_local_field"]:
            return np.ones(len(xyz))
        low, high = policy["handover_interval_arclength_m"]
        if not np.isfinite([low, high]).all() or high <= low:
            raise AtlasError("The one-sided handover interval is invalid.")
        along, _ = projected_route_coordinates(xyz, actor, dimensions=3, extend_endpoints=True)
        return np.clip((along - low) / (high - low), 0.0, 1.0)
    raise AtlasError("Retired spatial blend policy. Use Standard or Ultra.")


def blend_worlds(route_path, local_path, actor, policy, output_dir, *, name="Combined street"):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = output_dir / "receipt.json"
    identity = {
        "route_sha256": digest(route_path),
        "local_sha256": digest(local_path),
        "policy": policy,
        "trajectory": actor["samples"],
    }
    identity_path = output_dir / "input-identity.json"
    if identity_path.exists() and read(identity_path) != identity:
        raise AtlasError("A spatial blend input or policy changed. Use a separate variant directory.")
    if not identity_path.exists():
        save(identity_path, identity)
    if receipt_path.exists():
        receipt = read(receipt_path)
        if digest(output_dir / "street.ply") == receipt["output_sha256"]:
            return {"id": output_dir.name, "name": name, "ply_path": output_dir / "street.ply", "receipt": receipt_path}
        raise AtlasError("The completed blended field changed.")
    route, names = read_ply(route_path)
    local, local_names = read_ply(local_path)
    if names != local_names:
        raise AtlasError("The two Gaussian fields do not have matching schemas.")
    position_columns = [names.index(name) for name in ("x", "y", "z")]
    opacity_column = names.index("opacity")
    route_weight = 1 - local_weights(route[:, position_columns], actor, policy)
    local_weight = local_weights(local[:, position_columns], actor, policy)
    count = int(np.count_nonzero(route_weight > 0) + np.count_nonzero(local_weight > 0))
    temporary = output_dir / "street.ply.partial"
    if temporary.exists():
        temporary.unlink()
    header = (
        "ply\nformat binary_little_endian 1.0\nelement vertex "
        + str(count)
        + "\n"
        + "".join("property float " + field + "\n" for field in names)
        + "end_header\n"
    )
    reports = []
    with temporary.open("xb") as stream:
        stream.write(header.encode("ascii"))
        for role, rows, weights in [("route", route, route_weight), ("local", local, local_weight)]:
            for start in range(0, len(rows), 65536):
                w = weights[start : start + 65536]
                keep = w > 0
                block = np.array(rows[start : start + 65536][keep], copy=True)
                w = w[keep]
                mixed = w < 1
                alpha = 1 / (1 + np.exp(-np.clip(block[mixed, opacity_column].astype(float), -80, 80)))
                alpha = np.clip(alpha * w[mixed], 1e-8, 1 - 1e-8)
                block[mixed, opacity_column] = np.log(alpha / (1 - alpha))
                stream.write(block.astype("<f4", copy=False).tobytes())
            reports.append(
                {
                    "role": role,
                    "input_vertices": len(rows),
                    "retained_vertices": int(np.count_nonzero(weights > 0)),
                    "attenuated_vertices": int(np.count_nonzero((weights > 0) & (weights < 1))),
                    "discarded_zero_weight": int(np.count_nonzero(weights == 0)),
                }
            )
    temporary.replace(output_dir / "street.ply")
    receipt = {
        "created_utc": utc_now(),
        "output_vertices": count,
        "output_sha256": digest(output_dir / "street.ply"),
        "input_identity_sha256": digest(identity_path),
        "sources": reports,
        "coordinate_frame": "Original prepared metric Rig world, one persistent field at every timestamp.",
        "spatial_policy": (
            policy["support_basis"]
            if policy.get("blend_policy_version") == 3
            else "Bounded local anchor support in nearest trajectory arc coordinates, smoothstep fade up to6m; lateral support full within30m, fades to zero at50m. Stationary fallback20–35m radial fade."
        ),
        "support_interval_arclength_m": policy["support_interval_arclength_m"],
        "preserved": "Gaussian means, SH/color, scale and covariance rotations. Only opacity alpha is spatially weighted; zero-weight Gaussians discarded.",
        "not_performed": "No trajectory-time switching, geometry warping, alignment fitting, or manual scene-specific X boundary.",
        "status": "Experimental spatial composition; inspect matched chase and free-camera seams.",
    }
    save(receipt_path, receipt)
    return {"id": output_dir.name, "name": name, "ply_path": output_dir / "street.ply", "receipt": receipt_path}
