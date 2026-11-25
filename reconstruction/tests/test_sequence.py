import unittest
from sequence import nearest_sample


class SampleTests(unittest.TestCase):
    def test_selects_real_pts_around_irregular_intervals(self):
        self.assertEqual(nearest_sample([0,0.041,0.085,0.12],0.08),2)
        self.assertEqual(nearest_sample([0,0.04,0.08],0.02),0)
        self.assertEqual(nearest_sample([0,0.04],-1),0)
        self.assertEqual(nearest_sample([0,0.04],2),1)

    def test_empty_sequence_fails(self):
        with self.assertRaises(ValueError):nearest_sample([],0)
