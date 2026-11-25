import struct
import unittest

import numpy as np
import pycolmap
from calibration_epipolar import epipolar_errors
from calibration_survey import rank
from calibration_scale import distance_from_speed, fit_scale
from telemetry_timing import MARKER, parse_metadata, solve_offset
from timed_projection import distort, image_velocity, project


class CameraCalibrationTests(unittest.TestCase):
    def test_tesla_fields_and_relative_clock_sign(self):
        payload = (
            bytes([0x18, 0x96, 0x01, 0x25]) + struct.pack("<f", 2.75) + bytes([0x80])
        )
        data = parse_metadata(bytes([6]) + MARKER + payload)
        self.assertEqual(data, {3: 150, 4: 2.75})
        states = [{4: i} for i in range(25)]
        reference = (np.arange(25.0) + 0.02, states)
        target = (np.arange(25.0), states)
        self.assertAlmostEqual(
            solve_offset(reference, target)["median_offset_seconds"], 0.02
        )

    def test_distortion_and_velocity_match_a_conventional_camera(self):
        xyz = np.array([[0.4, -0.2, 1.0], [-0.3, 0.7, 1.0], [0.0, 0.0, 1.0]])
        params = np.array([100.0, 102.0, 64.0, 48.0, 0.03, -0.01, 0.002, 0.004])
        for model in ("OPENCV", "OPENCV_FISHEYE"):
            camera = pycolmap.Camera(model=model, width=128, height=96, params=params)
            ours = distort(
                xyz,
                np.tile(params, (len(xyz), 1)),
                np.full(len(xyz), model == "OPENCV_FISHEYE"),
            )
            np.testing.assert_allclose(ours, camera.img_from_cam(xyz), atol=1e-10)
        ego = np.zeros((3, 6))
        ego[:, 3] = [0.0, -1.0, -2.0]
        lens = np.array([[100.0, 100.0, 64.0, 48.0, 0.0, 0.0, 0.0, 0.0]])
        actual = project(
            ego,
            np.zeros((1, 6)),
            lens,
            np.array([[0.05, 0.02]]),
            np.array([[1.0, 0.0, 5.0], [0.0, 0.0, -1.0]]),
            np.zeros(2, int),
            np.ones(2, int),
            np.zeros(2),
            np.array([0.5, 0]),
            image_velocity(ego, [0, 1, 2]),
            np.array([False]),
            True,
        )
        np.testing.assert_allclose(actual[0], [62.8, 48.0])
        self.assertTrue(np.isnan(actual[1]).all())

    def test_raw_epipolar_error_is_in_pixels(self):
        camera = pycolmap.Camera(
            model="OPENCV", width=128, height=96, params=[100, 100, 64, 48, 0, 0, 0, 0]
        )
        pose = pycolmap.Rigid3d(pycolmap.Rotation3d(), np.array([-1.0, 0.0, 0.0]))
        left = np.array([[64.0, 48.0], [73.0, 37.0]])
        right = left + [-13.0, 2.0]
        np.testing.assert_allclose(
            epipolar_errors(camera, camera, pose, left, right), 2.0
        )

    def test_turn_selection_unwraps_heading_and_requires_motion(self):
        headings = [170, 175, 179, -176, -165]
        observations = [(2 * i, {4: 4.0, 13: h}) for i, h in enumerate(headings)]
        result = rank(observations)
        self.assertAlmostEqual(result["heading_change_deg"], 25.0)
        self.assertAlmostEqual(result["distance_meters"], 32.0)
        self.assertIsNone(rank([(t, {4: 0.0, 13: f[13]}) for t, f in observations]))

    def test_scale_uses_partial_intervals(self):
        self.assertAlmostEqual(
            distance_from_speed(
                np.array([0.0, 1.0, 2.0]), np.array([1.0, 3.0, 5.0]), 0.5, 1.5
            ),
            3.0,
        )
        self.assertAlmostEqual(
            fit_scale([{"trajectory_units": 2.0, "speed_integral_meters": 5.0}]), 2.5
        )
        with self.assertRaises(ValueError):
            fit_scale([{"trajectory_units": 0.0, "speed_integral_meters": 0.0}])
