import unittest

import numpy as np
from photometric.snapshot import transform_actor
from scipy.spatial.transform import Rotation


class ActorSnapshotTest(unittest.TestCase):
    def test_rotation_moves_shape_and_retains_directional_appearance(self):
        properties = [
            "x",
            "y",
            "z",
            *(f"rot_{i}" for i in range(4)),
            *(f"f_rest_{i}" for i in range(9)),
        ]
        vertices = np.zeros(1, dtype=[(name, "<f4") for name in properties])
        vertices["x"] = 1
        vertices["rot_0"] = 1
        coefficients = np.arange(9, dtype=float).reshape(3, 3) / 10
        for i, value in enumerate(coefficients.ravel()):
            vertices[f"f_rest_{i}"] = value
        pose = np.eye(4)
        pose[:3, :3] = Rotation.from_euler(
            "xyz", [20, 17, 73], degrees=True
        ).as_matrix()
        pose[:3, 3] = [2, 3, 1]
        transform_actor(vertices, pose)
        np.testing.assert_allclose(
            [vertices[name][0] for name in "xyz"], pose[:3, 0] + pose[:3, 3], atol=1e-6
        )
        orientation = [vertices[f"rot_{i}"][0] for i in [1, 2, 3, 0]]
        np.testing.assert_allclose(
            Rotation.from_quat(orientation).as_matrix(), pose[:3, :3], atol=1e-6
        )
        fitted = np.array([vertices[f"f_rest_{i}"][0] for i in range(9)]).reshape(3, 3)
        basis = np.array([[0.0, -1.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.0]])
        # Equality on the three coordinate basis directions implies equality for any ray.
        np.testing.assert_allclose(
            fitted @ basis, coefficients @ basis @ pose[:3, :3].T, atol=1e-6
        )
