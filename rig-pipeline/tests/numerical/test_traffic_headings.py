"""Stop/start noise must not insert full turns into a measured car trajectory."""
import unittest
import numpy as np
from scipy.signal import savgol_filter
from rig_pipeline.processing.traffic import motion_headings


class MotionHeadingTests(unittest.TestCase):
    def test_stopped_range_jitter_does_not_accumulate_a_turn_on_restart(self):
        direction=np.r_[np.zeros(8),np.linspace(0,-2*np.pi,15),np.zeros(8)]
        speed=np.r_[np.full(8,2.),np.full(15,.05),np.full(8,2.)]
        velocity=np.c_[np.cos(direction),np.sin(direction)]*speed[:,None]
        old=savgol_filter(np.where(speed>.7,np.unwrap(np.arctan2(velocity[:,1],velocity[:,0])),0),7,2)
        self.assertGreater(np.ptp(old),6.) # Fixture reproduces the old full-turn failure.
        original=velocity.copy();actual=motion_headings(velocity,0.,7)
        np.testing.assert_allclose(actual,0.,atol=1e-12)
        np.testing.assert_array_equal(velocity,original)

    def test_continuously_moving_turn_is_unchanged_including_pi_crossing(self):
        direction=np.linspace(2.5,4.4,35)
        velocity=np.c_[np.cos(direction),np.sin(direction)]*3.
        expected=savgol_filter(np.unwrap(np.arctan2(velocity[:,1],velocity[:,0])),7,2)
        actual=motion_headings(velocity,0.,7)
        np.testing.assert_array_equal(actual,expected)
        self.assertGreater(actual[-1]-actual[0],1.8)

    def test_stop_after_turn_holds_observed_heading_not_global_fallback(self):
        direction=np.r_[np.linspace(0,np.pi/2,21),np.full(8,np.pi/2),np.linspace(-3,3,15),np.full(9,np.pi/2)]
        speed=np.r_[np.full(29,3.),np.full(15,.02),np.full(9,3.)]
        velocity=np.c_[np.cos(direction),np.sin(direction)]*speed[:,None]
        actual=motion_headings(velocity,0.,7)
        np.testing.assert_allclose(actual[25:],np.pi/2,atol=1e-12)
        self.assertGreater(actual[20]-actual[0],1.4)

    def test_initial_stop_uses_first_supported_direction_without_spinning(self):
        velocity=np.r_[np.array([[.01,0],[0,.01],[-.01,0],[0,-.01],[.01,0]]),np.tile([0,2.],(10,1))]
        np.testing.assert_allclose(motion_headings(velocity,0.,7),np.pi/2,atol=1e-12)

    def test_no_supported_motion_retains_supplied_fallback(self):
        np.testing.assert_allclose(motion_headings(np.zeros((9,2)),2.2,7),2.2,atol=1e-12)

if __name__=='__main__':unittest.main()
