"""Exercise private uploads, owner-only publication and revocable public assets."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from rig_pipeline.api import create_app
from rig_pipeline.config import Settings, ROLES
from rig_pipeline.store import Store

ALICE = '11111111-1111-4111-8111-111111111111'
BOB = '22222222-2222-4222-8222-222222222222'

class SharingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root/'preflight.json').write_text(json.dumps({'ready': True}))
        self.rows = {}
        self.cloud = patch('rig_pipeline.api.Worlds').start().return_value
        def ensure(job, token):
            return self.rows.setdefault(job['id'], dict(id=job['id'], owner_id=job['owner_id'], title='World', creator_name='Creator', published=False, published_at=None))
        self.cloud.ensure.side_effect = ensure
        self.cloud.get.side_effect = lambda id, public=False: self.rows.get(id) if self.rows.get(id, {}).get('published') else None
        self.cloud.feed.side_effect = lambda offset: [r for r in self.rows.values() if r['published']]
        def publish(id, token, title, creator, published):
            self.rows[id].update(title=title, creator_name=creator, published=published, published_at='now' if published else None)
            return self.rows[id]
        self.cloud.publish.side_effect = publish
        with patch.dict('os.environ', {'RIG_AUTH_MODE':'email', 'SUPABASE_URL':'https://rig.example', 'SUPABASE_PUBLISHABLE_KEY':'test'}):
            self.app = create_app(Settings(self.root,self.root))
        self.client = TestClient(self.app)
        async def auth_get(client,url,headers):
            token=headers['Authorization']
            owner={'Bearer alice':ALICE,'Bearer bob':BOB}.get(token)
            return httpx.Response(200,json={'id':owner,'email_confirmed_at':'now','app_metadata':{'providers':['email']}}) if owner else httpx.Response(401)
        self.auth = patch('rig_pipeline.auth.httpx.AsyncClient.get',auth_get)
        self.auth.start()
        response=self.client.post('/jobs',data={'worldlabs_api_key':'test-personal-key'},headers={'Authorization':'Bearer alice','Idempotency-Key':'upload-001'},files={r:(r+'.mp4',r.encode()) for r in ROLES})
        self.assertEqual(response.status_code,202,response.text)
        self.id=response.json()['id']
        self.store=Store(self.root)
        self.body={'title':'A street','creator_name':'Ali','published':True}

    def tearDown(self):
        self.auth.stop();patch.stopall();self.client.close();self.temp.cleanup()

    def complete(self):
        self.store.finish(self.id,'succeeded')
        root=self.root/'jobs'/self.id/'artifacts';(root/'replay').mkdir(parents=True)
        (root/'video.mp4').write_bytes(b'0123456789')
        (root/'replay/index.html').write_text('<html>World</html>')
        (root/'timings.json').write_text('private timings')

    def test_private_upload_and_cross_user_access(self):
        self.assertFalse(self.rows[self.id]['published'])
        self.assertEqual(self.client.get('/explore').json()['worlds'],[])
        for path in [f'/jobs/{self.id}',f'/jobs/{self.id}/publication',f'/jobs/{self.id}/artifacts/video.mp4']:
            self.assertEqual(self.client.get(path,headers={'Authorization':'Bearer bob'}).status_code,404)
        self.assertEqual(self.client.post(f'/jobs/{self.id}/publication',headers={'Authorization':'Bearer bob'},json=self.body).status_code,404)
        self.assertEqual(self.client.get(f'/explore/{self.id}/assets/video.mp4').status_code,404)
        self.assertEqual(self.client.get('/jobs').status_code,401)

    def test_publish_range_read_and_unpublish(self):
        url=f'/jobs/{self.id}/publication';headers={'Authorization':'Bearer alice'}
        self.assertEqual(self.client.post(url,headers=headers,json=self.body).status_code,409)
        self.complete()
        self.assertEqual(self.client.post(url,headers=headers,json=self.body).status_code,200)
        self.assertEqual(len(self.client.get('/explore').json()['worlds']),1)
        self.assertNotIn('owner_id',self.client.get(f'/explore/{self.id}').json())
        response=self.client.get(f'/explore/{self.id}/assets/video.mp4',headers={'Range':'bytes=0-3'})
        self.assertEqual(response.status_code,206);self.assertEqual(response.content,b'0123')
        self.assertEqual(self.client.get(f'/explore/{self.id}/assets/replay/index.html').status_code,200)
        for asset in ['timings.json','inputs/front.mp4','replay/%2e%2e/timings.json']:
            self.assertEqual(self.client.get(f'/explore/{self.id}/assets/{asset}').status_code,404)
        self.client.post(url,headers=headers,json={**self.body,'published':False})
        self.assertEqual(self.client.get(f'/explore/{self.id}').status_code,404)
        self.assertEqual(self.client.get(f'/explore/{self.id}/assets/replay/index.html').status_code,404)

    def test_forged_cloud_owner_does_not_publish_local_artifacts(self):
        self.complete();self.rows[self.id].update(owner_id=BOB,published=True)
        self.assertEqual(self.client.get(f'/explore/{self.id}/assets/video.mp4').status_code,404)
        self.assertEqual(self.client.get('/explore').json()['worlds'],[])
