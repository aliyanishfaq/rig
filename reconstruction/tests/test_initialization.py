import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from evaluate_initialization import evaluate


class InitializationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        cameras = {}
        frames = []
        for camera in ("front", "back"):
            samples = [
                {"image": f"images/{camera}/{time}.jpg", "time_seconds": time}
                for time in (0, 1, 2)
            ]
            cameras[camera] = {"samples": samples}
            frames.extend(dict(sample, camera=camera) for sample in samples)
        self.write(
            "sequence.json",
            {
                "status": "frames_ready_calibration_pending",
                "event_id": "another-event",
                "segment_id": "another-segment",
                "cameras": cameras,
            },
        )
        self.write(
            "learned-matches/report.json",
            {
                "status": "ready_for_geometric_verification",
                "frames": frames,
            },
        )

    def write(self, name, report):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(report))

    def test_registration_cannot_cross_components_or_time(self):
        components = {
            4: ["front/0.jpg", "front/1.jpg", "back/1.jpg", "back/2.jpg"],
            2: ["back/0.jpg", "front/2.jpg"],
        }
        self.write(
            "learned-geometry/report.json",
            {
                "status": "diagnostic_not_calibration",
                "models": [
                    {"id": 2, "images": 4, "points": 100},
                    {"id": 4, "images": 2, "points": 50},
                ],
            },
        )

        for component in components:
            (self.root / "learned-geometry/sparse" / str(component)).mkdir(parents=True)

        def load_model(path):
            names = components[int(path.name)]
            images = {idx: SimpleNamespace(name=name) for idx, name in enumerate(names)}
            images[99] = SimpleNamespace(name="unregistered.jpg")
            return SimpleNamespace(
                images=images,
                reg_image_ids=lambda: list(range(len(names))),
                num_points3D=lambda: len(names) * 25,
            )

        with patch(
            "pycolmap.Reconstruction", side_effect=load_model
        ):
            result = evaluate(self.root)
        self.assertEqual(result["largest_component_id"], 4)
        self.assertEqual(result["attempted_images"], 6)
        self.assertEqual(result["registered_images"], 4)
        self.assertEqual(result["registered_camera_count"], 2)
        self.assertEqual(result["all_cameras_registered_instants"], 1)
        self.assertEqual(result["sampled_instants"], 3)
        self.assertAlmostEqual(result["worst_camera_coverage"], 2 / 3)

    def test_completed_empty_mapping_and_incomplete_mapping_are_distinct(self):
        self.write(
            "learned-geometry/report.json",
            {"status": "diagnostic_not_calibration", "models": []},
        )
        result = evaluate(self.root)
        self.assertIsNone(result["largest_component_id"])
        self.assertEqual(result["registered_images"], 0)
        self.assertEqual(result["all_cameras_registered_instants"], 0)
        self.assertEqual(result["worst_camera_coverage"], 0)
        self.write("learned-geometry/report.json", {"status": "failed", "models": []})
        with self.assertRaises(ValueError):
            evaluate(self.root)
