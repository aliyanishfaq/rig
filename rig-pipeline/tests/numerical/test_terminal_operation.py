"""CLI exit status must not discard a terminal accepted-operation checkpoint."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from rig_pipeline.providers.client import AtlasClient, AtlasError, read, save


class TerminalOperationTests(unittest.TestCase):
    def client(self, folder):
        client = object.__new__(AtlasClient)
        client.directory = Path(folder)
        client.executable = 'worldlabs-test-only'
        client.environment = {}
        client.schema = {}
        client.cancel_event = None
        client.poll_seconds = 0
        client.progress = Mock()
        client.submit_task = Mock(side_effect=AssertionError('Unexpected new submission'))
        return client

    def terminal(self):
        return {'id': 'accepted-operation', 'done': True, 'response': None,
                'metadata': {'state': 'FAILED', 'status': 'FAILED'},
                'error': {'code': 4, 'message': 'private-detail https://example.invalid/?token=private HTTP 503',
                          'details': [{'reason': 'EXECUTION_TIMEOUT'}]}}

    def response(self, payload, *, exit_code=1):
        return subprocess.CompletedProcess([], exit_code, json.dumps(payload), '')

    def checkpoint(self, folder, operation):
        stage = Path(folder) / 'cleanup'
        request = {'targetFrames': []}
        request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        save(stage / 'request.json', request)
        save(stage / 'submission.json', {'task': 'atlasChisel', 'request_sha256': request_hash,
             'idempotency_key': 'original-accepted-key', 'started_utc': '2026-11-26T12:00:00+00:00'})
        save(stage / 'operation.json', operation)
        return stage, request

    def test_exit_one_terminal_result_is_checkpointed_and_retry_never_resubmits(self):
        with tempfile.TemporaryDirectory() as folder, patch('rig_pipeline.providers.client.validate_request'), \
                patch('rig_pipeline.providers.client.time.sleep'), \
                patch('rig_pipeline.providers.client.subprocess.run', return_value=self.response(self.terminal())) as cli:
            client = self.client(folder)
            stage, request = self.checkpoint(folder, {'id': 'accepted-operation', 'done': False})
            before = {name: (stage / name).read_bytes() for name in ['request.json', 'submission.json']}
            with self.assertRaisesRegex(AtlasError, 'execution deadline') as raised:
                client.run('atlasChisel', request, 'cleanup')
            self.assertFalse(raised.exception.retryable)
            self.assertEqual(read(stage / 'operation.json'), self.terminal())
            timing = read(stage / 'timing.json')
            self.assertEqual(timing['status'], 'failed')
            self.assertEqual(timing['operation_id'], 'accepted-operation')
            cli.assert_called_once()
            self.assertEqual(cli.call_args.args[0], ['worldlabs-test-only', '--json', 'operations', 'get',
                                                   'accepted-operation', '--timeout', '15'])
            self.assertFalse((stage / 'outputs').exists())
            self.assertFalse((stage / 'poll-retries.json').exists())
            for _ in range(2):
                with self.assertRaisesRegex(AtlasError, 'cannot be resumed'):
                    client.run('atlasChisel', request, 'cleanup')
            cli.assert_called_once()
            client.submit_task.assert_not_called()
            self.assertEqual(read(stage / 'timing.json'), timing)
            self.assertEqual({name: (stage / name).read_bytes() for name in before}, before)
            client.progress.assert_called_with('cleanup', 'failed', str(raised.exception))
            for sensitive in ['private', 'https://', 'HTTP 503']:
                self.assertNotIn(sensitive, str(raised.exception))

    def test_nonzero_exit_requires_matching_terminal_operation_error(self):
        invalid = [
            {**self.terminal(), 'id': 'other-operation'},
            {**self.terminal(), 'done': False},
            {**self.terminal(), 'done': 'true'},
            {**self.terminal(), 'error': None},
            {**self.terminal(), 'error': {}},
            {'error': {'message': 'fetch failed'}},
            [], None,
        ]
        with tempfile.TemporaryDirectory() as folder:
            client = self.client(folder)
            for payload in invalid:
                with self.subTest(payload=payload), \
                        patch('rig_pipeline.providers.client.subprocess.run', return_value=self.response(payload)):
                    with self.assertRaises(AtlasError):
                        client.cli('poll', ['operations', 'get', 'accepted-operation'])

    def test_terminal_payload_never_overrides_upload_or_download_error(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch('rig_pipeline.providers.client.subprocess.run', return_value=self.response(self.terminal())):
            client = self.client(folder)
            for args in [['operations', 'download', 'accepted-operation'], ['assets', 'upload', 'image.png']]:
                with self.subTest(args=args), self.assertRaises(AtlasError):
                    client.cli('request', args)

    def test_transport_and_malformed_responses_keep_existing_error_behavior(self):
        with tempfile.TemporaryDirectory() as folder:
            client = self.client(folder)
            with patch('rig_pipeline.providers.client.subprocess.run',
                       return_value=self.response({'error': 'fetch failed'})):
                with self.assertRaises(AtlasError) as raised:
                    client.cli('poll', ['operations', 'get', 'accepted-operation'])
                self.assertTrue(raised.exception.retryable)
            for exit_code in [0, 1]:
                with self.subTest(exit_code=exit_code), \
                        patch('rig_pipeline.providers.client.subprocess.run',
                              return_value=subprocess.CompletedProcess([], exit_code, '{invalid-json', '')):
                    with self.assertRaises(AtlasError):
                        client.cli('poll', ['operations', 'get', 'accepted-operation'])

    def test_success_and_pending_reads_are_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            client = self.client(folder)
            for payload in [{'id': 'accepted-operation', 'done': False},
                            {'id': 'accepted-operation', 'done': True, 'response': {'frames': []}}]:
                with self.subTest(payload=payload), \
                        patch('rig_pipeline.providers.client.subprocess.run', return_value=self.response(payload, exit_code=0)):
                    self.assertEqual(client.cli('poll', ['operations', 'get', 'accepted-operation']), payload)

    def test_saved_generic_terminal_failure_stays_terminal_without_cli(self):
        with tempfile.TemporaryDirectory() as folder, patch('rig_pipeline.providers.client.validate_request'), \
                patch('rig_pipeline.providers.client.subprocess.run') as cli:
            client = self.client(folder)
            operation = {**self.terminal(), 'error': {'code': 13, 'details': None, 'message': 'private-secret'}}
            _, request = self.checkpoint(folder, operation)
            with self.assertRaisesRegex(AtlasError, 'terminal failure') as raised:
                client.run('atlasChisel', request, 'cleanup')
            self.assertFalse(raised.exception.retryable)
            self.assertNotIn('private-secret', str(raised.exception))
            cli.assert_not_called()
            client.submit_task.assert_not_called()


if __name__ == '__main__':
    unittest.main()
