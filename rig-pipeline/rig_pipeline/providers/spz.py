"""Decode Atlas's gzip SPZ v2 / SH0 to standard Gaussian PLY.

Positions, rotations, opacity and color use Niantic's published SPZ equations.
This deliberately rejects other versions and directional spherical harmonics;
rotating SH1+ coefficients requires a separate implementation. Atlas's observed
RDF-request-to-SPZ world-axis conversion is explicitly selected, never inferred.
"""

import argparse
import gzip
import json
from pathlib import Path
import struct

import numpy as np
from scipy.spatial.transform import Rotation

MAGIC = 0x5053474E
ATLAS_SPZ_TO_RIG = np.array([[0.0, 0, 1], [-1, 0, 0], [0, -1, 0]])
NAMES = (
    "x",
    "y",
    "z",
    "nx",
    "ny",
    "nz",
    "f_dc_0",
    "f_dc_1",
    "f_dc_2",
    "opacity",
    "scale_0",
    "scale_1",
    "scale_2",
    "rot_0",
    "rot_1",
    "rot_2",
    "rot_3",
)


def decode_bytes(data):
    if len(data) < 16:
        raise ValueError("Truncated SPZ header")
    magic, version, count, sh, fractional, flags, reserved = struct.unpack_from("<III4B", data)
    if magic != MAGIC or version != 2:
        raise ValueError("Only standard gzip SPZ version2 is supported")
    if sh != 0:
        raise ValueError("Only SH0 is supported; rotating higher-degree SH needs coefficient rotation")
    if reserved or fractional > 24 or not 0 < count <= 10_000_000:
        raise ValueError("Invalid SPZ header")
    if len(data) != 16 + count * 19:
        raise ValueError("SPZ payload size disagrees with its header")
    # Flags are retained in provenance; current Atlas files carry0x40 and do
    # not change this v2/SH0 byte layout. Do not silently reinterpret fields.
    if flags & ~0x41:
        raise ValueError("Unsupported SPZ flags")
    packed = np.frombuffer(data, dtype="u1", offset=16, count=count * 9).reshape(count, 3, 3).astype("i4")
    fixed = packed[:, :, 0] | (packed[:, :, 1] << 8) | (packed[:, :, 2] << 16)
    signed = np.where(fixed & 0x800000, fixed - (1 << 24), fixed)
    xyz = signed.astype(np.float64) / (1 << fractional)
    alpha = np.frombuffer(data, dtype="u1", offset=16 + count * 9, count=count).astype(np.float64) / 255
    color = (
        np.frombuffer(data, dtype="u1", offset=16 + count * 10, count=count * 3).reshape(count, 3).astype(np.float64)
    )
    color = (color / 255 - 0.5) / 0.15
    scales = (
        np.frombuffer(data, dtype="u1", offset=16 + count * 13, count=count * 3).reshape(count, 3).astype(np.float64)
        / 16
        - 10
    )
    quaternion_xyz = (
        np.frombuffer(data, dtype="u1", offset=16 + count * 16, count=count * 3).reshape(count, 3).astype(np.float64)
        / 127.5
        - 1
    )
    quaternion = np.column_stack((quaternion_xyz, np.sqrt(np.maximum(0, 1 - np.sum(quaternion_xyz**2, axis=1)))))
    quaternion /= np.linalg.norm(quaternion, axis=1, keepdims=True)
    return {
        "xyz": xyz,
        "alpha": alpha,
        "color_sh0": color,
        "scales_log": scales,
        "quaternion_xyzw": quaternion,
        "header": {"version": version, "count": count, "sh_degree": sh, "fractional_bits": fractional, "flags": flags},
    }


def read_spz(path):
    with gzip.open(path, "rb") as stream:
        header = stream.read(16)
        if len(header) != 16:
            raise ValueError("Truncated SPZ header")
        count = struct.unpack_from("<I", header, 8)[0]
        if not 0 < count <= 10_000_000:
            raise ValueError("SPZ count out of supported bounds")
        return decode_bytes(header + stream.read(count * 19 + 1))


def transform(cloud, rotation):
    rotation = np.asarray(rotation, dtype=float)
    if (
        rotation.shape != (3, 3)
        or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-7)
        or not np.isclose(np.linalg.det(rotation), 1)
    ):
        raise ValueError("Expected a proper3x3 rotation")
    result = dict(cloud)
    result["xyz"] = np.einsum("ni,ji->nj", cloud["xyz"], rotation)
    result["quaternion_xyzw"] = (
        Rotation.from_matrix(rotation) * Rotation.from_quat(cloud["quaternion_xyzw"])
    ).as_quat()
    return result


def write_ply(cloud, output, fixed_scale=None):
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    selected = cloud["alpha"] > 0.1 if fixed_scale is not None else np.ones(len(cloud["xyz"]), bool)
    rows = np.zeros((int(selected.sum()), len(NAMES)), dtype="<f4")
    rows[:, :3] = cloud["xyz"][selected]
    rows[:, 6:9] = cloud["color_sh0"][selected]
    # PLY stores logit opacity; finite endpoint clamping avoids inf shader math.
    alpha = np.clip(cloud["alpha"][selected], 1e-6, 1 - 1e-6)
    rows[:, 9] = np.log(alpha / (1 - alpha))
    rows[:, 10:13] = cloud["scales_log"][selected]
    rows[:, 13:] = cloud["quaternion_xyzw"][selected][:, [3, 0, 1, 2]]
    if fixed_scale is not None:
        if not np.isfinite(fixed_scale) or fixed_scale <= 0:
            raise ValueError("Fixed debug scale must be positive")
        rows[:, 9] = np.log(4)
        rows[:, 10:13] = np.log(fixed_scale)
        rows[:, 13:] = [1, 0, 0, 0]
    header = (
        "ply\nformat binary_little_endian 1.0\nelement vertex "
        + str(len(rows))
        + "\n"
        + "".join("property float " + name + "\n" for name in NAMES)
        + "end_header\n"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".partial")
    with temporary.open("xb") as stream:
        stream.write(header.encode())
        stream.write(rows.tobytes())
    temporary.replace(output)
    return len(rows)


def self_test():
    # Independently packed signed24-bit coordinates exercise both sign extremes.
    raw = np.array([[0, 4096, -4096], [-8388608, 8388607, 17]], dtype=np.int64)
    unsigned = raw & 0xFFFFFF
    positions = np.stack((unsigned & 255, (unsigned >> 8) & 255, (unsigned >> 16) & 255), -1).astype("u1").tobytes()
    fixture = struct.pack("<III4B", MAGIC, 2, 2, 0, 12, 64, 0) + positions
    fixture += bytes([0, 255]) + bytes([128] * 6) + bytes([160] * 6) + bytes([128] * 6)
    decoded = decode_bytes(fixture)
    np.testing.assert_allclose(decoded["xyz"], raw / 4096)
    np.testing.assert_allclose(decoded["alpha"], [0, 1])
    np.testing.assert_allclose(decoded["scales_log"], 0)
    np.testing.assert_allclose(np.linalg.norm(decoded["quaternion_xyzw"], axis=1), 1)
    moved = transform(decoded, ATLAS_SPZ_TO_RIG)
    restored = transform(moved, ATLAS_SPZ_TO_RIG.T)
    np.testing.assert_allclose(restored["xyz"], decoded["xyz"])
    np.testing.assert_allclose(
        Rotation.from_quat(restored["quaternion_xyzw"]).as_matrix(),
        Rotation.from_quat(decoded["quaternion_xyzw"]).as_matrix(),
        atol=1e-7,
    )
    anisotropic = dict(decoded)
    anisotropic["scales_log"] = np.log([[0.1, 0.3, 1.2], [0.4, 0.2, 0.05]])
    anisotropic["quaternion_xyzw"] = Rotation.from_rotvec([[0.3, -0.2, 0.5], [-0.1, 0.6, 0.2]]).as_quat()
    rotated = transform(anisotropic, ATLAS_SPZ_TO_RIG)
    before = Rotation.from_quat(anisotropic["quaternion_xyzw"]).as_matrix()
    after = Rotation.from_quat(rotated["quaternion_xyzw"]).as_matrix()
    for index in range(2):
        variances = np.diag(np.exp(anisotropic["scales_log"][index] * 2))
        expected = ATLAS_SPZ_TO_RIG @ before[index] @ variances @ before[index].T @ ATLAS_SPZ_TO_RIG.T
        np.testing.assert_allclose(after[index] @ variances @ after[index].T, expected, atol=1e-7)
    for invalid in (
        fixture[:-1],
        fixture + b"x",
        fixture[:4] + struct.pack("<I", 3) + fixture[8:],
        fixture[:12] + bytes([1]) + fixture[13:],
    ):
        try:
            decode_bytes(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid or unsupported SPZ accepted")
    print(
        "SPZ signed24-bit, endpoint opacity, quaternion norm, transform roundtrip, anisotropic covariance and format rejection tests passed"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?")
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--atlas-rdf-to-rig", action="store_true")
    parser.add_argument(
        "--fixed-scale", type=float, help="Diagnostic only: replace all retained Gaussian shapes with fixed spheres"
    )
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.source is None or args.output is None:
        parser.error("source and output required")
    else:
        cloud = read_spz(args.source)
        if args.atlas_rdf_to_rig:
            cloud = transform(cloud, ATLAS_SPZ_TO_RIG)
        count = write_ply(cloud, args.output, args.fixed_scale)
        print(
            json.dumps(
                {
                    "output": str(args.output),
                    "count": count,
                    "header": cloud["header"],
                    "world": "Rig" if args.atlas_rdf_to_rig else "raw SPZ",
                    "diagnostic_fixed_scale": args.fixed_scale,
                }
            )
        )
