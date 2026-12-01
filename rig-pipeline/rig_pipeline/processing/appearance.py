"""Photographic paint and lamp factors for complete traffic meshes.

glTF baseColorFactor/emissiveFactor are normalized linear values. Camera RGB
bytes are sRGB; their transfer function must be decoded before assignment.
Write factors after mesh export to avoid trimesh's uint8 factor quantization.
The patch preserves binary geometry, scene nodes and all non-material JSON.
"""

import json
from pathlib import Path
import struct
import hashlib
import shutil
import time
import numpy as np


def srgb8_to_linear(rgb):
    values = np.asarray(rgb, dtype=float)
    if values.shape != (3,) or not np.isfinite(values).all() or np.any(values < 0) or np.any(values > 255):
        raise ValueError("Expected three finite sRGB channel values in 0..255")
    values /= 255.0
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4).tolist()


def body_paint_pixels(rgb, silhouette, bbox):
    """Mask-supported lower-central panels avoid typical lamps and windows.

    Exclusion is spatial, not based on hue: genuinely red paint remains red.
    Empty/weak support returns no measurement instead of sampling background.
    """
    rgb = np.asarray(rgb)
    silhouette = np.asarray(silhouette, dtype=bool)
    if rgb.ndim != 3 or rgb.shape[2] != 3 or silhouette.shape != rgb.shape[:2]:
        raise ValueError("Image and silhouette dimensions must match")
    x0, y0, x1, y1 = np.asarray(bbox, dtype=float)
    if not np.isfinite([x0, y0, x1, y1]).all() or x1 <= x0 or y1 <= y0:
        raise ValueError("Invalid vehicle bounding box")
    yy, xx = np.mgrid[: rgb.shape[0], : rgb.shape[1]]
    support = silhouette & (xx > x0 + 0.24 * (x1 - x0)) & (xx < x0 + 0.76 * (x1 - x0))
    support &= (yy > y0 + 0.58 * (y1 - y0)) & (yy < y0 + 0.83 * (y1 - y0))
    values = rgb[support]
    return values if len(values) >= 20 else np.empty((0, 3), dtype=rgb.dtype)


def apply_vehicle_materials(path, srgb_color):
    """Correct paint and opaque lamp lenses in one exported GLB, atomically."""
    path = Path(path)
    source = path.read_bytes()
    if len(source) < 20:
        raise ValueError("Truncated GLB")
    magic, version, length, json_length, chunk_type = struct.unpack_from("<IIIII", source)
    if (
        magic != 0x46546C67
        or version != 2
        or length != len(source)
        or chunk_type != 0x4E4F534A
        or 20 + json_length > length
    ):
        raise ValueError("Invalid GLB header")
    document = json.loads(source[20 : 20 + json_length])
    binary = source[20 + json_length :]
    linear = srgb8_to_linear(srgb_color)
    changes = []
    for material in document.get("materials", []):
        name = material.get("name", "").lower()
        if name in ["paint", "paint_body", "body color fitted to observed pixels"]:
            pbr = material.setdefault("pbrMetallicRoughness", {})
            pbr["baseColorFactor"] = linear + [1.0]
            pbr.pop("baseColorTexture", None)
            changes.append(name)
        # Preserve glass and neutral reflectors. Opaque outer lamp lenses must
        # carry their own color/emission rather than cover luminous internals.
        if "lens_red" in name or "light_rear" in name or "lamp_red" in name or name == "rear lights":
            material.setdefault("pbrMetallicRoughness", {})["baseColorFactor"] = [0.3, 0.006, 0.003, 1.0]
            material["emissiveFactor"] = [0.45, 0.004, 0.002]
            material["alphaMode"] = "OPAQUE"
            changes.append(name)
        elif name == "lens" or "light_front" in name or name == "headlights":
            material.setdefault("pbrMetallicRoughness", {})["baseColorFactor"] = [0.65, 0.68, 0.7, 1.0]
            material["emissiveFactor"] = [0.3, 0.32, 0.34]
            material["alphaMode"] = "OPAQUE"
            changes.append(name)
    encoded = json.dumps(document, separators=(",", ":"), allow_nan=False).encode()
    encoded += b" " * (-len(encoded) % 4)
    header = struct.pack("<IIIII", magic, version, 20 + len(encoded) + len(binary), len(encoded), chunk_type)
    temporary = path.with_suffix(path.suffix + ".material-partial")
    temporary.write_bytes(header + encoded + binary)
    temporary.replace(path)
    return {
        "paint_srgb": list(srgb_color),
        "paint_linear": linear,
        "materials_changed": changes,
        "geometry_preserved": True,
        "policy": "linear-paint-spatial-body-sampling-and-lamp-lenses-v1",
    }


def recolor_traffic(source_manifest, output_dir):
    """Create a new appearance-only manifest without changing a measured job.

    This optional post-benchmark path reuses all exact observations, track
    samples and geometry. It never reruns association, fitting or a model.
    """
    from rig_pipeline.processing.traffic import appearance_color

    start = time.monotonic()
    source_manifest, output_dir = Path(source_manifest), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    manifest = json.loads(source_manifest.read_text())
    changes = []
    for actor in manifest["actors"]:
        evidence_path = source_manifest.parent / (actor["id"] + "-evidence.json")
        evidence = json.loads(evidence_path.read_text())
        color = appearance_color(evidence["source_observations"])
        original = Path(actor["file"])
        destination = output_dir / (actor["id"] + ".glb")
        shutil.copy2(original, destination)
        detail = apply_vehicle_materials(destination, color)
        evidence["original_color_rgb"] = evidence.get("color_rgb")
        evidence["color_rgb"] = color
        evidence["material_policy"] = detail
        evidence["asset_sha256"] = hashlib.sha256(destination.read_bytes()).hexdigest()
        (output_dir / evidence_path.name).write_text(json.dumps(evidence, indent=2) + "\n")
        actor["file"] = str(destination.resolve())
        changes.append(
            {
                "id": actor["id"],
                "source_sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
                "output_sha256": evidence["asset_sha256"],
                **detail,
            }
        )
    manifest["appearance_derivative"] = {
        "source_manifest_sha256": hashlib.sha256(source_manifest.read_bytes()).hexdigest(),
        "seconds": time.monotonic() - start,
        "unchanged": ["samples", "dimensions", "geometry", "track acceptance"],
        "actors": changes,
    }
    target = output_dir / "manifest.json"
    target.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
    return target
