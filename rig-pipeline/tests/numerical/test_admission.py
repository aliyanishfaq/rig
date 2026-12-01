import contextlib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import httpx
from rig_pipeline.providers.client import AtlasClient,AtlasError,read,save,digest
from rig_pipeline.providers.admission import submit_saved,retry_after_seconds


def fixture(root):
    client=object.__new__(AtlasClient);client.directory=root/'private';client.environment={'WLT_API_KEY':'test-only'}
    client.cancel_event=None;client.progress=lambda*args:None
    client.schema={'paths':{'/api/v2/tasks:atlasGenerate':{}},'components':{'securitySchemes':{'ApiKeyAuth':{'in':'header','name':'WLT-Api-Key','type':'apiKey'}}}}
    request={'targetCameras':[]};intent={'task':'atlasGenerate','request_sha256':hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':')).encode()).hexdigest(),'idempotency_key':'original-task-key','started_utc':'2026-11-25T00:00:00+00:00'}
    save(client.directory/'generation/request.json',request);save(client.directory/'generation/submission.json',intent)
    return client,request,intent


@contextlib.contextmanager
def fake_clock():
    value=[0.]
    with patch('rig_pipeline.providers.admission.time.monotonic',side_effect=lambda:value[0]),patch('rig_pipeline.providers.admission.time.time',side_effect=lambda:1000+value[0]),patch('rig_pipeline.providers.admission.time.sleep',side_effect=lambda n:value.__setitem__(0,value[0]+n)),patch('rig_pipeline.providers.admission.random.uniform',return_value=.5):
        yield value


class AdmissionTests(unittest.TestCase):
    def test_retry_after_and_same_body_key_preserved(self):
        with tempfile.TemporaryDirectory()as folder,fake_clock()as clock:
            root=Path(folder);client,request,intent=fixture(root);calls=[];before=digest(client.directory/'generation/submission.json')
            def handler(req):
                calls.append(req);self.assertEqual(req.headers['Idempotency-Key'],'original-task-key');self.assertEqual(json.loads(req.content),request)
                return httpx.Response(429,json={'code':'RATE_LIMIT_EXCEEDED'},headers={'Retry-After':'2'})if len(calls)==1 else httpx.Response(201,json={'id':'same-op','done':False})
            result=submit_saved(client,'atlasGenerate',request,'generation',intent,transport=httpx.MockTransport(handler),gate_dir=root/'gate',max_seconds=10)
            self.assertEqual(result['id'],'same-op');self.assertEqual(len(calls),2);self.assertEqual(clock[0],2.5)
            self.assertEqual(digest(client.directory/'generation/submission.json'),before)
            self.assertEqual(read(client.directory/'generation/timing.json')['started_utc'],intent['started_utc'])
            audit=read(client.directory/'generation/admission.json');self.assertEqual(audit['attempts'][0]['code'],'RATE_LIMIT_EXCEEDED')

    def test_shared_cooldown_prevents_other_client_from_bursting(self):
        with tempfile.TemporaryDirectory()as folder,fake_clock():
            root=Path(folder);a,request,ia=fixture(root/'a');b,_,ib=fixture(root/'b');calls=[]
            def limited(req):calls.append(req);return httpx.Response(429,json={'code':'CONCURRENCY_LIMIT_EXCEEDED'},headers={'Retry-After':'20'})
            with self.assertRaises(AtlasError):submit_saved(a,'atlasGenerate',request,'generation',ia,transport=httpx.MockTransport(limited),gate_dir=root/'gate',max_seconds=5)
            with self.assertRaises(AtlasError):submit_saved(b,'atlasGenerate',request,'generation',ib,transport=httpx.MockTransport(lambda _:self.fail('Shared cooldown bypassed')),gate_dir=root/'gate',max_seconds=5)
            self.assertEqual(len(calls),1)

    def test_uncertain_transport_reuses_key_and_checkpoint_skips_resubmission(self):
        with tempfile.TemporaryDirectory()as folder,fake_clock():
            root=Path(folder);client,request,intent=fixture(root);calls=[]
            def handler(req):
                calls.append(req.headers['Idempotency-Key'])
                if len(calls)==1:raise httpx.ReadTimeout('Injected missing response',request=req)
                return httpx.Response(200,json={'id':'already-created','done':False})
            result=submit_saved(client,'atlasGenerate',request,'generation',intent,transport=httpx.MockTransport(handler),gate_dir=root/'gate',max_seconds=60)
            self.assertEqual(calls,['original-task-key']*2)
            timing=read(client.directory/'generation/timing.json')
            self.assertEqual(submit_saved(client,'atlasGenerate',request,'generation',intent,transport=httpx.MockTransport(lambda _:self.fail('Duplicate submission')),gate_dir=root/'gate'),result)
            self.assertEqual(read(client.directory/'generation/timing.json'),timing)

    def test_permanent_billing_error_is_not_retried(self):
        with tempfile.TemporaryDirectory()as folder,fake_clock()as clock:
            root=Path(folder);client,request,intent=fixture(root);calls=[]
            def handler(req):calls.append(req);return httpx.Response(402,json={'code':'CREDITS_UNAVAILABLE'})
            with self.assertRaisesRegex(AtlasError,'credits'):submit_saved(client,'atlasGenerate',request,'generation',intent,transport=httpx.MockTransport(handler),gate_dir=root/'gate')
            self.assertEqual(len(calls),1);self.assertEqual(clock[0],0)

    def test_cancellation_and_untrusted_endpoint_prevent_requests(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);client,request,intent=fixture(root);client.cancel_event=threading.Event();client.cancel_event.set()
            transport=httpx.MockTransport(lambda _:self.fail('Unwanted request'))
            with self.assertRaises(AtlasError):submit_saved(client,'atlasGenerate',request,'generation',intent,transport=transport,gate_dir=root/'gate')
            client.cancel_event.clear();client.schema['servers']=[{'url':'https://untrusted.invalid'}]
            with self.assertRaises(AtlasError):submit_saved(client,'atlasGenerate',request,'generation',intent,transport=transport,gate_dir=root/'gate')

    def test_other_process_lock_is_respected(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);client,request,intent=fixture(root);gate=root/'gate';gate.mkdir()
            code="import fcntl,sys;f=open(sys.argv[1],'a');fcntl.flock(f,fcntl.LOCK_EX);print('ready',flush=True);sys.stdin.read(1)"
            child=subprocess.Popen([sys.executable,'-c',code,str(gate/'submissions.lock')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(),'ready')
                with self.assertRaises(AtlasError):submit_saved(client,'atlasGenerate',request,'generation',intent,transport=httpx.MockTransport(lambda _:self.fail('Cross-process gate bypassed')),gate_dir=gate,max_seconds=.1)
            finally:
                child.communicate('x',timeout=2)

    def test_retry_after_dates_and_invalid_values(self):
        self.assertEqual(retry_after_seconds('3'),3)
        self.assertEqual(retry_after_seconds('Thu, 01 Jan 1970 00:00:10 GMT',now=2),8)
        for value in ['bad','nan','inf',None]:self.assertIsNone(retry_after_seconds(value))

    def test_bounded_attempts_do_not_reset_idempotency(self):
        with tempfile.TemporaryDirectory()as folder,fake_clock():
            root=Path(folder);client,request,intent=fixture(root);keys=[]
            def handler(req):keys.append(req.headers['Idempotency-Key']);return httpx.Response(503,json={'code':'UNAVAILABLE'},headers={'Retry-After':'0'})
            with self.assertRaises(AtlasError):submit_saved(client,'atlasGenerate',request,'generation',intent,transport=httpx.MockTransport(handler),gate_dir=root/'gate',max_attempts=3,max_seconds=10)
            self.assertEqual(keys,['original-task-key']*3)


if __name__=='__main__':unittest.main()
