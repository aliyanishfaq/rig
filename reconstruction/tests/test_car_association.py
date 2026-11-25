import unittest

import cv2
import numpy as np
from car_association import CameraTracker
from track_cars import rear_body_candidate


def scene(boxes):
    image = np.zeros((60, 140, 3), np.uint8)
    observations = []
    for x, color in boxes:
        polygon = [[x, 18], [x + 22, 18], [x + 22, 38], [x, 38]]
        cv2.fillPoly(image, [np.asarray(polygon, np.int32)], color)
        observations.append(
            {
                "class_name": "car",
                "confidence": 0.95,
                "bbox": [x, 18, x + 22, 38],
                "polygon": polygon,
            }
        )
    return image, observations


class VehicleAssociationTests(unittest.TestCase):
    def test_full_rear_body_is_excluded_but_visible_clipped_car_is_kept(self):
        shape = (622, 960)
        body = {"bbox": [7, 111, 959, 604]}
        clipped_vehicle = {"bbox": [0, 154, 174, 393]}
        self.assertTrue(rear_body_candidate("back", shape, body))
        self.assertFalse(rear_body_candidate("back", shape, clipped_vehicle))
        self.assertFalse(rear_body_candidate("front", shape, body))

    def test_detection_order_does_not_reassign_ids(self):
        tracker = CameraTracker("front")
        red, blue = (20, 40, 200), (200, 40, 20)
        initial = tracker.step(0, *scene([(10, red), (100, blue)]))
        moved = tracker.step(1, *scene([(96, blue), (14, red)]))
        self.assertEqual(initial[0]["track_id"], moved[1]["track_id"])
        self.assertEqual(initial[1]["track_id"], moved[0]["track_id"])

    def test_missing_detections_are_absent_and_long_gaps_retire_the_id(self):
        tracker = CameraTracker("back")
        first = tracker.step(0, *scene([(25, (30, 90, 180))]))[0]["track_id"]
        for frame in range(1, 6):
            self.assertEqual(tracker.step(frame, *scene([])), [])
        later = tracker.step(6, *scene([(25, (30, 90, 180))]))[0]["track_id"]
        self.assertNotEqual(first, later)
