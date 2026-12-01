"""E01 independent admission contracts; no provider/network calls."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from rig_pipeline.providers.admission import submit_saved
from rig_pipeline.providers import admission
from rig_pipeline.providers.client import AtlasClient, AtlasError, read, save
from test_admission import fake_clock


def fixture(root, task):
    client = object.__new__(AtlasClient)
    client.directory = root
    client.environment = {'WLT_API_KEY': 'test-only'}
    client.cancel_event = None
    client.progress = lambda *args: None
    client.schema = {'paths': {'/api/v2/tasks:' + task: {}}, 'components': {
        'securitySchemes': {'ApiKeyAuth': {'in': 'header', 'name': 'WLT-Api-Key', 'type': 'apiKey'}}}}
    request = {'sentinel': task}
    intent = {'task': task, 'request_sha256': hashlib.sha256(json.dumps(
        request, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
        'idempotency_key': 'original-key-' + root.name, 'started_utc': '2026-11-26T00:00:00+00:00'}
    save(root / 'stage/request.json', request)
    save(root / 'stage/submission.json', intent)
    return client, request, intent


def submit(root, gate, task, handler, **kwargs):
    c, request, intent = fixture(root, task)
    return submit_saved(c, task, request, 'stage', intent, transport=httpx.MockTransport(handler),
                        gate_dir=gate, **kwargs)


class ScopedAdmissionTests(unittest.TestCase):
    def test_concurrent_resumes_preserve_accepted_attempt_and_both_sessions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            client, request, intent = fixture(root / 'shared', 'atlasChisel')
            original_gate = admission._gate
            both_loaded = threading.Barrier(2)
            calls = []

            @contextmanager
            def synchronized_gate(*args, **kwargs):
                # Both callers have read the old audit before either can submit.
                both_loaded.wait(timeout=3)
                with original_gate(*args, **kwargs) as path:
                    yield path

            def resume():
                return submit_saved(client, 'atlasChisel', request, 'stage', intent,
                    gate_dir=root / 'gate', max_seconds=5,
                    transport=httpx.MockTransport(lambda req: calls.append(req) or
                        httpx.Response(201, json={'id': 'accepted-once'})))

            with patch.object(admission, '_gate', synchronized_gate), ThreadPoolExecutor(2) as pool:
                futures = [pool.submit(resume) for _ in range(2)]
                self.assertEqual([f.result(timeout=5)['id'] for f in futures], ['accepted-once'] * 2)
            audit = read(client.directory / 'stage/admission.json')
            self.assertEqual(len(calls), 1)
            self.assertEqual(audit['status'], 'accepted')
            self.assertEqual(audit['operation_id'], 'accepted-once')
            self.assertEqual(audit['accepted_utc'], read(client.directory / 'stage/timing.json')['accepted_utc'])
            self.assertEqual(len(audit['attempts']), 1)
            self.assertEqual(len(audit['sessions']), 2)
            self.assertEqual(len({s['session_id'] for s in audit['sessions']}), 2)
            self.assertTrue(all('finished_utc' in s for s in audit['sessions']))

    def test_cancelled_concurrent_resume_keeps_other_callers_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            client, request, intent = fixture(root / 'shared', 'atlasChisel')
            cancelled = object.__new__(AtlasClient)
            cancelled.__dict__.update(client.__dict__)
            cancelled.cancel_event = threading.Event()
            original_gate = admission._gate
            both_loaded = threading.Barrier(2)
            accepted = threading.Event()
            calls = []

            @contextmanager
            def synchronized_gate(current, *args, **kwargs):
                both_loaded.wait(timeout=3)
                if current is cancelled:
                    self.assertTrue(accepted.wait(timeout=3))
                    current.cancel_event.set()
                with original_gate(current, *args, **kwargs) as path:
                    yield path

            def resume(current):
                try:
                    return submit_saved(current, 'atlasChisel', request, 'stage', intent,
                        gate_dir=root / 'gate', max_seconds=5,
                        transport=httpx.MockTransport(lambda req: calls.append(req) or
                            httpx.Response(201, json={'id': 'accepted-once'})))
                finally:
                    if current is client:
                        accepted.set()

            with patch.object(admission, '_gate', synchronized_gate), ThreadPoolExecutor(2) as pool:
                a, b = pool.submit(resume, client), pool.submit(resume, cancelled)
                self.assertEqual(a.result(timeout=5)['id'], 'accepted-once')
                with self.assertRaises(AtlasError):
                    b.result(timeout=5)
            audit = read(client.directory / 'stage/admission.json')
            self.assertEqual(len(calls), 1)
            self.assertEqual(audit['status'], 'accepted')
            self.assertEqual(audit['operation_id'], 'accepted-once')
            self.assertEqual(len(audit['attempts']), 1)
            self.assertEqual(len(audit['sessions']), 2)
            self.assertTrue(all('finished_utc' in s for s in audit['sessions']))

    def limit(self, root, gate, *, task='posedImages2Splats', code='CONCURRENCY_LIMIT_EXCEEDED', detail=None):
        if detail is None:
            detail = 'too many open posedImages2Splats submissions for this account'
        with self.assertRaises(AtlasError):
            submit(root, gate, task, lambda _: httpx.Response(429, json={'code': code, 'detail': detail},
                   headers={'Retry-After': '300'}), max_attempts=1)

    def test_splat_limit_does_not_hold_cleanup_but_remains_after_cleanup_success(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock() as clock:
            root = Path(folder); gate = root / 'gate'
            self.limit(root / 'splat', gate)
            calls = []
            result = submit(root / 'cleanup', gate, 'atlasChisel',
                            lambda req: calls.append((clock[0], json.loads(req.content))) or
                            httpx.Response(201, json={'id': 'cleanup-op'}), max_seconds=10)
            self.assertEqual(result['id'], 'cleanup-op')
            self.assertEqual(calls, [(1., {'sentinel': 'atlasChisel'})])
            with self.assertRaises(AtlasError):
                submit(root / 'other-splat', gate, 'posedImages2Splats',
                       lambda _: self.fail('Task cooldown erased by cleanup success'), max_seconds=10)
            self.assertEqual(read(gate / 'state.json')['task_cooldowns']['posedImages2Splats']['until'], 1300.5)

    def test_same_task_waits_full_retry_after_without_changing_body_or_key(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock() as clock:
            root = Path(folder); gate = root / 'gate'
            self.limit(root / 'splat', gate)
            calls = []
            submit(root / 'other-splat', gate, 'posedImages2Splats',
                   lambda req: calls.append((clock[0], json.loads(req.content), req.headers['Idempotency-Key'])) or
                   httpx.Response(201, json={'id': 'splat-op'}), max_seconds=400)
            self.assertEqual(calls, [(300.5, {'sentinel': 'posedImages2Splats'}, 'original-key-other-splat')])

    def test_rate_limits_still_block_every_task(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock():
            root = Path(folder); gate = root / 'gate'
            self.limit(root / 'splat', gate, code='RATE_LIMIT_EXCEEDED')
            with self.assertRaises(AtlasError):
                submit(root / 'cleanup', gate, 'atlasChisel', lambda _: self.fail('Global limit bypassed'), max_seconds=10)

    def test_unknown_concurrency_details_and_task_mismatches_remain_global(self):
        for detail in ['too many submissions', 'too many open atlasChisel submissions for this account',
                       'too many open posedImages2Splats submissions for this account; account also full']:
            with self.subTest(detail=detail), tempfile.TemporaryDirectory() as folder, fake_clock():
                root = Path(folder); gate = root / 'gate'
                self.limit(root / 'splat', gate, detail=detail)
                with self.assertRaises(AtlasError):
                    submit(root / 'cleanup', gate, 'atlasChisel', lambda _: self.fail('Unknown limit bypassed'), max_seconds=10)

    def test_legacy_global_cooldown_is_honored(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock() as clock:
            root = Path(folder); gate = root / 'gate'
            save(gate / 'state.json', {'next_allowed_epoch': 1017., 'reason': 'CONCURRENCY_LIMIT_EXCEEDED'})
            submit(root / 'cleanup', gate, 'atlasChisel', lambda _: httpx.Response(201, json={'id': 'op'}), max_seconds=30)
            self.assertEqual(clock[0], 17.)

    def test_multiple_task_cooldowns_survive_independent_successes(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock() as clock:
            root = Path(folder); gate = root / 'gate'
            self.limit(root / 'splat', gate)
            self.limit(root / 'chisel', gate, task='atlasChisel',
                       detail='too many open atlasChisel submissions for this account')
            submit(root / 'generate', gate, 'atlasGenerate', lambda _: httpx.Response(201, json={'id': 'op'}), max_seconds=10)
            self.assertEqual(clock[0], 2.)
            self.assertEqual(set(read(gate / 'state.json')['task_cooldowns']), {'atlasChisel', 'posedImages2Splats'})

    def test_audit_attributes_actual_sleep_separately_from_request_duration(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock() as clock:
            root = Path(folder); gate = root / 'gate'
            save(gate / 'state.json', {'next_allowed_epoch': 1010., 'reason': 'RATE_LIMIT_EXCEEDED', 'source_task': 'atlasGenerate'})
            def handler(req):
                clock[0] += .75
                return httpx.Response(201, json={'id': 'op'})
            submit(root / 'cleanup', gate, 'atlasChisel', handler, max_seconds=30)
            audit = read(root / 'cleanup/stage/admission.json'); metrics = audit['sessions'][0]
            self.assertEqual(metrics['cooldown_wait_seconds'], 10.)
            self.assertEqual(metrics['http_seconds'], .75)
            self.assertEqual(metrics['elapsed_seconds'], 10.75)
            self.assertEqual(metrics['cooldowns'][0]['source_task'], 'atlasGenerate')
            self.assertEqual(metrics['cooldowns'][0]['scope'], 'account')
            self.assertEqual(audit['attempts'][0]['http_seconds'], .75)

    def test_real_contended_lock_wait_is_recorded(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); gate = root / 'gate'; gate.mkdir()
            code = "import fcntl,sys,time;f=open(sys.argv[1],'a');fcntl.flock(f,fcntl.LOCK_EX);print('ready',flush=True);time.sleep(.3)"
            child = subprocess.Popen([sys.executable, '-c', code, str(gate / 'submissions.lock')], stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'ready')
                submit(root / 'cleanup', gate, 'atlasChisel', lambda _: httpx.Response(201, json={'id': 'op'}), max_seconds=3)
                metrics = read(root / 'cleanup/stage/admission.json')['sessions'][0]
                self.assertGreater(metrics['lock_wait_seconds'], .25)
                self.assertEqual(metrics['cooldown_wait_seconds'], 0.)
                self.assertLess(metrics['http_seconds'], .1)
            finally:
                child.wait(timeout=2); child.stdout.close()

    def test_cancellation_during_cooldown_never_submits_and_records_partial_wait(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); gate = root / 'gate'
            save(gate / 'state.json', {'next_allowed_epoch': time.time() + 1., 'reason': 'RATE_LIMIT_EXCEEDED'})
            c, request, intent = fixture(root / 'cleanup', 'atlasChisel'); c.cancel_event = threading.Event()
            timer = threading.Timer(.05, c.cancel_event.set); timer.start()
            try:
                with self.assertRaises(AtlasError):
                    submit_saved(c, 'atlasChisel', request, 'stage', intent, transport=httpx.MockTransport(
                        lambda _: self.fail('Cancelled cooldown submitted')), gate_dir=gate, max_seconds=3)
                audit = read(c.directory / 'stage/admission.json')
                self.assertEqual(audit['status'], 'interrupted')
                self.assertGreater(audit['sessions'][0]['cooldown_wait_seconds'], .02)
                self.assertLess(audit['sessions'][0]['cooldown_wait_seconds'], .5)
            finally:
                timer.join()

    def test_budget_rejection_records_requested_wait_but_not_time_not_slept(self):
        with tempfile.TemporaryDirectory() as folder, fake_clock():
            root = Path(folder); gate = root / 'gate'
            save(gate / 'state.json', {'next_allowed_epoch': 1300., 'reason': 'RATE_LIMIT_EXCEEDED'})
            with self.assertRaises(AtlasError):
                submit(root / 'cleanup', gate, 'atlasChisel', lambda _: self.fail('Overbudget request'), max_seconds=10)
            metrics = read(root / 'cleanup/stage/admission.json')['sessions'][0]
            self.assertEqual(metrics['cooldown_wait_seconds'], 0.)
            self.assertEqual(metrics['cooldowns'][0]['requested_seconds'], 300.)


if __name__ == '__main__':
    unittest.main()
