"""Per-user API and artifact isolation, with a mocked Supabase Auth server."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from rig_pipeline.api import create_app
from rig_pipeline.config import Settings, ROLES

ALICE='11111111-1111-4111-8111-111111111111'
BOB='22222222-2222-4222-8222-222222222222'

class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        (self.root/'preflight.json').write_text(json.dumps({'ready':True}))
        with patch.dict('os.environ',{'RIG_AUTH_MODE':'google','SUPABASE_URL':'https://rig.example','SUPABASE_PUBLISHABLE_KEY':'test-publishable'}):
            self.app=create_app(Settings(self.root,self.root))
        self.client=TestClient(self.app)
        async def auth_get(client,url,headers):
            token=headers['Authorization']
            if token=='Bearer unavailable':raise httpx.ConnectError('unavailable')
            owner={'Bearer alice':ALICE,'Bearer bob':BOB}.get(token)
            return httpx.Response(200,json={'id':owner,'app_metadata':{'providers':['google']}}) if owner else httpx.Response(401)
        self.auth_patch=patch('rig_pipeline.auth.httpx.AsyncClient.get',auth_get)
        self.auth_patch.start()
    def tearDown(self):
        self.auth_patch.stop();self.client.close();self.temp.cleanup()
    def headers(self,user):return {'Authorization':'Bearer '+user,'Idempotency-Key':'same-key-001'}
    def submit(self,user):
        return self.client.post('/jobs',data={'worldlabs_api_key':'test-personal-key'},headers=self.headers(user),files={role:(role+'.mp4',role.encode()) for role in ROLES})
    def test_owner_is_verified_and_idempotency_is_per_user(self):
        alice=self.submit('alice').json();bob=self.submit('bob').json()
        self.assertNotEqual(alice['id'],bob['id'])
        self.assertEqual(self.submit('alice').json()['id'],alice['id'])
        self.assertEqual(alice['owner_id'],ALICE)
        for user,job in [('alice',alice),('bob',bob)]:
            self.assertEqual([j['id'] for j in self.client.get('/jobs',headers=self.headers(user)).json()['jobs']],[job['id']])
    def test_foreign_job_cannot_be_read_retried_reviewed_or_rendered(self):
        job=self.submit('alice').json();base='/jobs/'+job['id']
        for method,path in [('GET',base),('POST',base+'/retry'),('POST',base+'/review'),('GET',base+'/artifacts/video.mp4'),('GET',base+'/replay/'),('GET',base+'/replay/world.json'),('GET',base+'/preview/replay/'),('GET',base+'/preview/artifacts/video.mp4')]:
            with self.subTest(path=path):
                kwargs={'json':{'decision':'approved'}} if path.endswith('/review') else {}
                self.assertEqual(self.client.request(method,path,headers=self.headers('bob'),**kwargs).status_code,404)
        self.assertEqual(self.client.get(base,headers=self.headers('alice')).status_code,200)
    def test_missing_invalid_expired_and_spoofed_identity_are_rejected(self):
        for headers in [{},{'X-User-ID':ALICE},{'Authorization':'Bearer expired'},{'Authorization':'Bearer forged'}]:
            self.assertEqual(self.client.get('/jobs',headers=headers).status_code,401)
        self.assertEqual(self.client.get('/jobs',headers=self.headers('unavailable')).status_code,503)
    def test_final_replay_readiness_does_not_bypass_owner_or_movie_gate(self):
        job=self.submit('alice').json();base='/jobs/'+job['id']
        root=self.root/'jobs'/job['id']/'artifacts/replay';root.mkdir(parents=True)
        (root/'index.html').write_text('ready world')
        self.app.state.store.publish_final_replay(job['id'],{'interactive_elapsed_seconds':10})
        self.assertEqual(self.client.get(base+'/replay/',headers=self.headers('alice')).text,'ready world')
        self.assertEqual(self.client.get(base+'/replay/',headers=self.headers('bob')).status_code,404)
        self.assertEqual(self.client.get(base+'/replay/').status_code,401)
        self.assertEqual(self.client.get(base+'/artifacts/video.mp4',headers=self.headers('alice')).status_code,409)
    def test_legacy_jobs_stay_unassigned(self):
        job=self.submit('alice').json()
        self.app.state.store.mutate(job['id'],lambda j:j.pop('owner_id'))
        self.assertEqual(self.client.get('/jobs',headers=self.headers('alice')).json()['jobs'],[])
        self.assertEqual(self.client.get('/jobs/'+job['id'],headers=self.headers('alice')).status_code,404)
    def test_frontend_backend_auth_mismatch_fails_closed(self):
        self.assertEqual(self.client.get('/jobs',headers={**self.headers('alice'),'x-rig-auth-mode':'local'}).status_code,503)

if __name__=='__main__':unittest.main()
