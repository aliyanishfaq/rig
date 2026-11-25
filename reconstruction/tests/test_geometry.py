import unittest
from types import SimpleNamespace
import numpy as np
from geometry_metrics import rig_consistency
from validate_joint import reproject_pixels
from learned_matches import candidate_pairs


class GeometryTests(unittest.TestCase):
    def test_missing_reference_reports_no_overlap_without_mutating_iteration(self):
        model = SimpleNamespace(images={1:SimpleNamespace(name='back/000000.jpg')})
        self.assertEqual(rig_consistency(model), {'back': {'shared_frames': 0}})

    def test_world_to_camera_translation_reprojects_to_expected_pixel(self):
        intrinsic = np.array([[100,0,50],[0,100,50],[0,0,1]])
        a = np.eye(4)
        b = np.eye(4)
        b[0,3] = -1
        pixels, positive = reproject_pixels(np.array([[50,50]]), np.array([10]), intrinsic, intrinsic, a, b)
        np.testing.assert_allclose(pixels, [[40,50]])
        self.assertTrue(positive[0])

    def test_points_behind_target_camera_are_rejected(self):
        target = np.eye(4)
        target[2,3] = -20
        _, positive = reproject_pixels(np.array([[0,0]]), np.array([10]), np.eye(3), np.eye(3), np.eye(4), target)
        self.assertFalse(positive[0])

    def test_pair_graph_links_neighbors_and_nearby_time_only(self):
        frames = [{'camera':'front','time_seconds':0}, {'camera':'left_pillar','time_seconds':2},
                  {'camera':'back','time_seconds':0}, {'camera':'front','time_seconds':10}]
        self.assertEqual(list(candidate_pairs(frames)), [(0,1)])
