import unittest
import numpy as np
from depth_alignment import fit_inverse_depth, evaluate_depth
from world_points import fuse_static


class DepthAlignmentTests(unittest.TestCase):
    def test_recovers_depth_scale_and_offset_with_outliers(self):
        relative = np.linspace(1,8,200)
        depth = 1/(relative*.12+.03)
        noisy = depth.copy()
        noisy[3::17] *= 4
        fit = fit_inverse_depth(relative,noisy)
        np.testing.assert_allclose(evaluate_depth(relative,fit),depth,rtol=.05)

    def test_rejects_degenerate_depth_anchors(self):
        with self.assertRaises(ValueError):
            fit_inverse_depth(np.ones(100),np.arange(1,101))

    def test_dense_single_view_does_not_count_as_multiview_support(self):
        cloud = np.array([[.01,.01,.01,1,0,0],[.02,.02,.02,0,1,0]],dtype=np.float32)
        self.assertEqual(len(fuse_static([cloud])),0)
        fused = fuse_static([cloud,cloud[:1]])
        self.assertEqual(len(fused),1)
        self.assertTrue(np.isfinite(fused).all())

    def test_empty_clouds_are_valid(self):
        self.assertEqual(fuse_static([np.empty((0,6))]).shape,(0,6))
