"""Bounded transport retries of accepted operations; never repeat billable submissions."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from rig_pipeline.providers.client import AtlasClient, AtlasError, read, transient_service_error


class PollRetryTests(unittest.TestCase):
    def client(self, directory):
        client = object.__new__(AtlasClient)
        client.directory = Path(directory)
        client.cancel_event = None
        client.progress = lambda *args: None
        return client

    def test_only_transport_and_retryable_statuses_are_classified(self):
        for raw in ['{"error":"fetch failed"}', 'ECONNRESET', 'HTTP 503', 'statusCode: 429']:
            self.assertTrue(transient_service_error(raw), raw)
        for raw in ['CREDITS_UNAVAILABLE', 'SPEND_LIMIT_EXCEEDED', 'UNAUTHENTICATED', 'HTTP 401', 'HTTP 400', 'bad request']:
            self.assertFalse(transient_service_error(raw), raw)

    def test_read_retries_keep_exact_operation_and_never_submit(self):
        with tempfile.TemporaryDirectory() as directory:
            client = self.client(directory)
            calls = []
            def cli(label, arguments, timeout):
                calls.append((arguments, timeout))
                if len(calls) < 3:
                    raise AtlasError('Temporary network interruption.', retryable=True)
                return {'id': 'original-operation', 'done': True}
            client.cli = cli
            with patch('rig_pipeline.providers.client.time.sleep') as sleep:
                result = client.poll_operation('original-operation', 'refinement')
            self.assertTrue(result['done'])
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])
            self.assertEqual(calls, [(['operations', 'get', 'original-operation', '--timeout', '15'], 20)] * 3)
            receipt = read(Path(directory) / 'refinement/poll-retries.json')
            self.assertEqual(len(receipt['attempts']), 2)
            self.assertEqual(receipt['operation_id'], 'original-operation')

    def test_retries_are_bounded_and_permanent_failure_does_not_wait(self):
        with tempfile.TemporaryDirectory() as directory:
            client = self.client(directory)
            calls = []
            def cli(*args, **kwargs):
                calls.append(args)
                raise AtlasError('Temporary network interruption.', retryable=True)
            client.cli = cli
            with patch('rig_pipeline.providers.client.time.sleep') as sleep:
                with self.assertRaises(AtlasError):
                    client.poll_operation('original-operation', 'refinement')
            self.assertEqual(len(calls), 4)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2, 4])
            def permanent(*args, **kwargs):
                raise AtlasError('Credentials rejected.')
            client.cli = permanent
            with patch('rig_pipeline.providers.client.time.sleep') as sleep:
                with self.assertRaises(AtlasError):
                    client.poll_operation('original-operation', 'refinement')
            sleep.assert_not_called()

    def test_cancellation_prevents_any_poll_or_wait(self):
        with tempfile.TemporaryDirectory() as directory:
            client = self.client(directory)
            client.cancel_event = threading.Event()
            client.cancel_event.set()
            client.cli = lambda *args, **kwargs: self.fail('CLI invoked after cancellation')
            with self.assertRaises(AtlasError):
                client.poll_operation('original-operation', 'refinement')


if __name__ == '__main__':
    unittest.main()
