import unittest
from types import SimpleNamespace

import numpy as np
from traffic.paint import subdivide
from traffic.photo_patch import coherent_labels, matched_pixels
from traffic.scene import fit_road
from traffic.trajectory import fit_trajectory, held_contact_errors
from traffic.turning import yaw_rotation


def observations(times):
    return [
        SimpleNamespace(time=t, camera="front", position=np.array([float(t), 0, 2 * float(t)]))
        for t in times
    ]


class TrafficGeometryTests(unittest.TestCase):
    def test_linear_tracks_keep_observation_times_and_gaps(self):
        times = [0, 0.125, 0.375, 0.5, 2, 2.125, 2.25, 2.375, 2.5]
        samples, _ = fit_trajectory(observations(times), 1.0)
        self.assertEqual([s["t"] for s in samples], times)
        np.testing.assert_allclose(
            [s["position"] for s in samples], [s.position for s in observations(times)], atol=1e-8
        )

    def test_holdout_prediction_uses_position_from_removed_timestamp(self):
        data = observations(np.arange(12) / 8.0)
        data[2].position[0] += 2
        self.assertAlmostEqual(held_contact_errors(data, 1.0)[0], 2.0)

    def test_road_rejects_landmarks_above_road(self):
        rng = np.random.default_rng(7)
        points = rng.uniform(-4, 4, (500, 3))
        points[:, 1] = -0.8 + 0.03 * points[:, 2]
        points[::6, 1] += 1.5
        normal, offset, height, quality = fit_road(points, np.zeros((13, 3)))
        self.assertAlmostEqual(height, offset)
        self.assertGreater(normal[1], 0.99)
        self.assertLess(quality["median_held_error_over_camera_height"], 1e-6)

    def test_color_subdivision_preserves_geometry_and_shared_edges(self):
        xy = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        normals = np.array([[0.0, 0.0, 1.0]] * 4)
        vertices, triangles, new_normals = subdivide(xy, faces, normals)
        self.assertEqual(len(vertices), 9)
        self.assertEqual(len(triangles), 8)
        area = (
            np.linalg.norm(
                np.cross(
                    vertices[triangles[:, 1]] - vertices[triangles[:, 0]],
                    vertices[triangles[:, 2]] - vertices[triangles[:, 0]],
                ),
                axis=1,
            ).sum()
            / 2
        )
        self.assertAlmostEqual(area, 1.0)
        np.testing.assert_allclose(new_normals[:, 2], 1.0)

    def test_texture_fit_preserves_exact_already_aligned_projection(self):
        view = SimpleNamespace(
            sample=SimpleNamespace(size=(32, 24)),
            low=np.array([5, 5]),
            mask=np.ones((12, 16), bool),
        )
        pixels = np.array([[5, 5], [20, 5], [20, 16], [5, 16], [12, 10]], dtype="int32")
        source, inside, overlap = matched_pixels(pixels, np.full(5, 3.0), view)
        np.testing.assert_allclose(source, pixels, atol=1.0e-6)
        self.assertTrue(inside.all())
        self.assertAlmostEqual(overlap, 1.0)

    def test_texture_adjacency_cannot_paint_hidden_faces(self):
        faces = np.array([[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 5]])
        quality = np.array([[0.6, 0.3, 0.0, 0.0], [0.0, 0.5, 0.3, 0.0]])
        labels = coherent_labels(quality, faces)
        self.assertEqual(labels[-1], -1)
        for i in range(3):
            self.assertGreater(quality[labels[i], i], 0.0)

    def test_heading_convention_matches_three_world_up_axis(self):
        np.testing.assert_allclose(
            yaw_rotation(np.pi / 2) @ [0.0, 0.0, 1.0], [1.0, 0.0, 0.0], atol=1e-8
        )


if __name__ == "__main__":
    unittest.main()
