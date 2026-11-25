"""Put a learned moving actor into the learned static Gaussian field at a recorded time."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation


def get_columns(vertices, names):
    return np.column_stack([vertices[name] for name in names])


def put_columns(vertices, names, values):
    for index, name in enumerate(names):
        vertices[name] = values[:, index]


def transform_actor(vertices, transform):
    rotation = transform[:3, :3]
    if (
        not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-5)
        or np.linalg.det(rotation) < 0
    ):
        raise ValueError("Expected a rigid actor pose")
    xyz = ["x", "y", "z"]
    positions = np.einsum("ij,nj->ni", rotation, get_columns(vertices, xyz))
    positions += transform[:3, 3]
    if not np.isfinite(positions).all():
        raise ValueError("Actor pose produced nonfinite Gaussian positions")
    put_columns(vertices, xyz, positions)
    quaternion_names = [f"rot_{i}" for i in range(4)]
    quaternions = get_columns(vertices, quaternion_names)
    poses = Rotation.from_matrix(rotation) * Rotation.from_quat(
        quaternions[:, [1, 2, 3, 0]]
    )
    put_columns(vertices, quaternion_names, poses.as_quat()[:, [3, 0, 1, 2]])
    # First-order 3DGS SH basis uses (-y,z,-x). Rotate the color lobe with the moving body.
    basis = np.array([[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.0]])
    rotate_coefficients = basis @ rotation.T @ basis.T
    harmonics = [f"f_rest_{i}" for i in range(9)]
    body_sh = get_columns(vertices, harmonics).reshape(len(vertices), 3, 3)
    rotated_sh = np.einsum("nck,kl->ncl", body_sh, rotate_coefficients)
    put_columns(vertices, harmonics, rotated_sh.reshape(len(vertices), 9))


def snapshot(background, actor, cameras, at_time, output):
    from plyfile import PlyData, PlyElement

    rows = json.loads(cameras.read_text())["views"]
    nearest = min(rows, key=lambda row: abs(row["time_seconds"] - at_time))
    if abs(nearest["time_seconds"] - at_time) > 1e-5:
        raise ValueError("Snapshot requires an observed track timestamp")
    world_vertices = PlyData.read(str(background))["vertex"].data
    vehicle = PlyData.read(str(actor))["vertex"].data.copy()
    if world_vertices.dtype.names != vehicle.dtype.names:
        raise ValueError("Scene and actor must use matching Gaussian fields")
    transform_actor(vehicle, np.asarray(nearest["world_from_actor"]))
    all_vertices = np.concatenate([world_vertices, vehicle])
    result = PlyData(
        [PlyElement.describe(all_vertices, "vertex")], text=False, byte_order="<"
    )
    result.write(str(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("background", "actor", "cameras", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--time", type=float, required=True)
    args = parser.parse_args()
    snapshot(args.background, args.actor, args.cameras, args.time, args.output)
