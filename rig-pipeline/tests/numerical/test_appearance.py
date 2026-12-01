"""Exposure correction must preserve inputs and safely resume private work."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rig_pipeline.providers.appearance import match_source_exposure
from rig_pipeline.providers.client import AtlasError, digest, read, save


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        source = self.root / 'source.ply'; source.write_bytes(b'exact source field')
        self.result = {'id': 'local-refined', 'ply_path': source, 'receipt': self.root / 'source.json'}
        actor = self.root / 'actor.json'; save(actor, {'id': 'ego'})
        calibration = self.root / 'calibration.json'; save(calibration, {'cameras': {}})
        views = []
        for i in range(6):
            image = self.root / f'{i}.png'; image.write_bytes(f'image{i}'.encode())
            mask = self.root / f'{i}-mask.png'; mask.write_bytes(b'mask')
            views.append({'id': str(i), 'split': 'train', 'c2w': [[1]],
                          'image_path': str(image), 'image_sha256': digest(image),
                          'keep_mask_path': str(mask), 'keep_mask_sha256': digest(mask)})
        self.manifest = {'views': views, 'ego_actor_path': str(actor),
                         'render_calibration_path': str(calibration), 'duration_seconds': 24}
        self.policy = {'context_indices': list(range(6))}; self.output = self.root / 'exposure'
        self.score = {'mae': .2, 'shared_gain_mae': .1, 'shared_rgb_gain': [1.5, 1.4, 1.3],
                      'views': [{'mae': .2, 'shared_gain_mae': .1} for _ in range(6)]}

    def evaluate(self, prepared, replay, output, **kwargs):
        save(output / 'scores.json', {'worlds': {'local': self.score}})

    def correct(self, source, scores, world, output):
        output.mkdir(); (output / 'street.ply').write_bytes(b'corrected field')
        save(output / 'receipt.json', {'output_sha256': digest(output / 'street.ply')})

    def run_match(self, evaluate=None, correct=None):
        with patch('rig_pipeline.processing.configuration', return_value={'credits': str(self.root / 'credits.md')}), \
             patch('generative_street.source_quality.evaluate', side_effect=evaluate or self.evaluate) as render, \
             patch('generative_street.field_appearance.correct', side_effect=correct or self.correct) as apply:
            value = match_source_exposure(self.result, self.manifest, self.policy, self.output)
            return value, render.call_count, apply.call_count

    def test_reserved_photo_is_rejected_before_rendering(self):
        self.manifest['views'][2]['split'] = 'holdout'
        with self.assertRaisesRegex(AtlasError, 'conditioning photographs only'):
            self.run_match()
        self.assertFalse((self.output / 'score').exists())

    def test_contradictory_views_keep_exact_original_field(self):
        self.score['views'][0]['shared_gain_mae'] = .3
        self.score['views'][1]['shared_gain_mae'] = .3
        value, rendered, applied = self.run_match()
        self.assertEqual(value['ply_path'], self.result['ply_path'])
        self.assertEqual((rendered, applied), (1, 0))
        self.assertFalse(read(value['receipt'])['accepted'])

    def test_too_few_usable_cameras_keep_original_even_when_gain_improves(self):
        self.score['views'] = self.score['views'][:3]
        value, _, applied = self.run_match()
        self.assertEqual(value['ply_path'], self.result['ply_path']); self.assertEqual(applied, 0)

    def test_no_static_support_falls_back_but_render_errors_are_not_hidden(self):
        def empty(*args, **kwargs):
            raise ValueError('No retained static camera evidence remains')
        value, _, applied = self.run_match(evaluate=empty)
        self.assertEqual(value['ply_path'], self.result['ply_path']); self.assertEqual(applied, 0)
        self.output = self.root / 'separate-exposure'
        def broken(*args, **kwargs):
            raise ValueError('Conditioning image or keep mask changed')
        with self.assertRaisesRegex(ValueError, 'keep mask changed'):
            self.run_match(evaluate=broken)

    def test_cache_reuses_exact_field_and_rejects_changed_source(self):
        first, _, _ = self.run_match(); second, rendered, applied = self.run_match()
        self.assertEqual(first, second); self.assertEqual((rendered, applied), (0, 0))
        self.result['ply_path'].write_bytes(b'different field')
        with self.assertRaisesRegex(AtlasError, 'Exposure inputs changed'):
            self.run_match()

    def test_cache_rejects_changed_correction(self):
        result, _, _ = self.run_match(); result['ply_path'].write_bytes(b'corrupt corrected field')
        with self.assertRaisesRegex(AtlasError, 'source-matched street changed'):
            self.run_match()

    def test_cache_rechecks_frozen_photo_bytes(self):
        self.run_match(); Path(self.manifest['views'][0]['image_path']).write_bytes(b'changed photo')
        with self.assertRaisesRegex(AtlasError, 'photograph or mask changed'):
            self.run_match()

    def test_interrupted_private_correction_is_rebuilt_without_rerendering(self):
        original = digest(self.result['ply_path'])
        def interrupted(source, scores, world, output):
            output.mkdir(); (output / 'street.ply').write_bytes(b'partial')
            raise InterruptedError('controlled stop')
        with self.assertRaises(InterruptedError):
            self.run_match(correct=interrupted)
        self.assertFalse((self.output / 'receipt.json').exists())
        result, rendered, applied = self.run_match()
        self.assertEqual((rendered, applied), (0, 1))
        self.assertEqual(result['ply_path'].read_bytes(), b'corrected field')
        self.assertEqual(digest(self.result['ply_path']), original)


if __name__ == '__main__': unittest.main()
