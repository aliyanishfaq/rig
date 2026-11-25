import unittest
import numpy as np
from mask_static import static_mask


class StaticMaskTests(unittest.TestCase):
    def test_excludes_actor_and_boundary_but_retains_distant_static_pixels(self):
        labels = np.zeros((30, 30), dtype=np.uint8)
        labels[15, 15] = 13
        mask = static_mask(labels, [10, 13])
        self.assertEqual(mask[15, 15], 0)
        self.assertEqual(mask[10, 10], 0)
        self.assertEqual(mask[0, 0], 255)
        self.assertEqual(mask.dtype, np.uint8)

    def test_excluded_full_frame_has_no_features(self):
        mask = static_mask(np.full((20, 20), 10), [10, 13])
        self.assertFalse(mask.any())
