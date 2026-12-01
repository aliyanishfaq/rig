"""Source routing and durable sparse-resume behavior for traffic inference."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from rig_pipeline.processing.traffic import _prefetch_vehicle_detections


class TrafficBatchingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.views = []
        for index in range(11):
            path = Path(self.temporary.name) / f'{index}.png'
            Image.new('RGB', (8, 8), (index, 0, 0)).save(path)
            self.views.append({'id': f'camera-{index}', 'image': str(path)})
        self.calls = []
        self.checkpoints = []
        self.cache = {}
        self.postprocess = patch('drive_replay.perception.vehicle_instances', side_effect=lambda value: value)
        self.postprocess.start()
        self.addCleanup(self.postprocess.stop)

    def detector(self, inputs):
        sources = [round(float(image[0, 0, 0]) * 255) for image in inputs]
        self.calls.append(sources)
        return [[{'source': source}] for source in sources]

    def checkpoint(self):
        self.checkpoints.append(copy.deepcopy(self.cache))

    def consume(self):
        linked = []
        for index, view in enumerate(self.views):
            if view['id'] not in self.cache:
                _prefetch_vehicle_detections(self.views, index, self.cache, self.detector, self.checkpoint)
            linked.append(self.cache[view['id']])
        return linked

    def test_partial_final_batch_keeps_source_and_tracker_order(self):
        linked = self.consume()
        self.assertEqual(self.calls, [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10]])
        self.assertEqual(linked, [[{'source': index}] for index in range(11)])
        self.assertEqual([len(state) for state in self.checkpoints], [4, 8, 11])

    def test_sparse_resume_only_infers_missing_views_and_preserves_cache(self):
        seeded = {f'camera-{index}': [{'cached': index}] for index in [0, 2, 5, 7, 9]}
        self.cache.update(copy.deepcopy(seeded))
        linked = self.consume()
        self.assertEqual(self.calls, [[1, 3, 4, 6], [8, 10]])
        self.assertEqual([len(state) for state in self.checkpoints], [9, 11])
        self.assertEqual({key: self.cache[key] for key in seeded}, seeded)
        for index, output in enumerate(linked):
            self.assertEqual(output, seeded.get(f'camera-{index}', [{'source': index}]))

    def test_completed_batch_survives_interruption_and_resume(self):
        _prefetch_vehicle_detections(self.views, 0, self.cache, self.detector, self.checkpoint)
        saved = copy.deepcopy(self.checkpoints[-1])
        with patch('drive_replay.perception.vehicle_instances', side_effect=[[], RuntimeError('interrupted')]):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                _prefetch_vehicle_detections(self.views, 4, self.cache, self.detector, self.checkpoint)
        self.assertEqual(self.cache, saved)
        self.assertEqual(len(self.checkpoints), 1)
        self.calls.clear()
        self.cache = saved
        self.consume()
        self.assertEqual(self.calls, [[4, 5, 6, 7], [8, 9, 10]])

    def test_wrong_prediction_count_does_not_checkpoint_partial_batch(self):
        with self.assertRaisesRegex(ValueError, 'number of predictions'):
            _prefetch_vehicle_detections(self.views, 0, self.cache, lambda inputs: [[]], self.checkpoint)
        self.assertEqual(self.cache, {})
        self.assertEqual(self.checkpoints, [])

    def test_complete_cache_never_runs_detector(self):
        self.cache.update({view['id']: [] for view in self.views})
        _prefetch_vehicle_detections(self.views, 0, self.cache, self.detector, self.checkpoint)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.checkpoints, [])


if __name__ == '__main__':
    unittest.main()
