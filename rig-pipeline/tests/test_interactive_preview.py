"""Interactive publication never exposes an unfinished movie or final approval."""
import json
import shutil
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch
from types import SimpleNamespace, ModuleType

from fastapi.testclient import TestClient
from rig_pipeline.api import create_app
from rig_pipeline.config import Settings, ROLES
from rig_pipeline.worker import verify_interactive_replay, run_job
from rig_pipeline.processing import publish_and_render


class InteractivePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'preflight.json').write_text('{"ready":true}')
        self.app = create_app(Settings(self.root, self.root))
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.store = self.app.state.store
        response = self.client.post('/jobs', files={r:(r+'.mp4',r.encode()) for r in ROLES},
                                    headers={'Idempotency-Key':'early-replay-test'})
        self.job_id = response.json()['id']
        self.store.claim()
        self.directory = self.root / 'jobs' / self.job_id
        self.replay = self.directory / 'artifacts/preview/replay'
        self.replay.mkdir(parents=True)
        (self.replay / 'index.html').write_text('interactive world')
        (self.replay / 'street.ply').write_bytes(b'field')
        (self.replay / 'ego.glb').write_bytes(b'car')
        (self.replay / 'worlds.json').write_text(json.dumps({'worlds':[{'id':'street','file':'street.ply'}],
            'defaultWorld':'street','actors':[{'id':'ego','file':'ego.glb'}],'egoActor':'ego'}))
        self.base = '/jobs/' + self.job_id

    def test_world_survives_video_failure_without_exposing_partial_video(self):
        (self.replay.parent / 'video.mp4').write_bytes(b'incomplete encoding')
        counts = verify_interactive_replay(self.replay)
        self.store.publish_replay_preview(self.job_id, {'interactive_elapsed_seconds':120, 'summary':counts})
        first_ready = self.store.get(self.job_id)['preview']['replay_ready_at']
        self.store.finish(self.job_id, 'failed', error='Encoder stopped')
        state = self.client.get(self.base).json()
        self.assertIn('replay_url', state['preview_artifacts'])
        self.assertNotIn('video_url', state['preview_artifacts'])
        self.assertEqual(self.client.get(self.base+'/preview/replay/').status_code,200)
        self.assertEqual(self.client.get(self.base+'/preview/artifacts/video.mp4').status_code,409)
        self.assertEqual(self.client.get(self.base+'/preview/replay/%2e%2e/video.mp4').status_code,404)
        self.assertEqual(self.client.post(self.base+'/review',json={'decision':'approved'}).status_code,409)
        self.store.retry(self.job_id)
        self.store.publish_replay_preview(self.job_id, {'interactive_elapsed_seconds':999})
        self.assertEqual(self.store.get(self.job_id)['preview']['interactive_elapsed_seconds'],120)
        self.store.publish_preview(self.job_id, {'elapsed_seconds':180})
        self.assertEqual(self.store.get(self.job_id)['preview']['replay_ready_at'],first_ready)
        self.assertIn('video_url', self.client.get(self.base).json()['preview_artifacts'])

    def test_missing_or_external_geometry_cannot_be_published(self):
        geometry = self.replay / 'street.ply'
        geometry.unlink()
        with self.assertRaises(ValueError): verify_interactive_replay(self.replay)
        external = self.directory / 'private.ply'
        external.write_bytes(b'private geometry')
        geometry.symlink_to(external)
        with self.assertRaises(ValueError): verify_interactive_replay(self.replay)
        self.assertEqual(self.client.get(self.base+'/preview/replay/').status_code,409)

    def test_processing_callback_precedes_encoder_and_requires_published_world(self):
        events=[]
        prepared=self.directory/'prepared.json';prepared.write_text('{"warnings":[]}')
        world={'ply_path':self.replay/'street.ply'}
        def stage(name, request, config, emit, cancel_event=None):
            events.append(name)
            if name=='render':
                self.assertEqual(events,['publish','interactive-ready','render'])
                self.assertEqual(self.client.get(self.base+'/preview/replay/').status_code,200)
                self.assertEqual(self.client.get(self.base+'/preview/artifacts/video.mp4').status_code,409)
                raise RuntimeError('Interrupted encoder')
        def early(replay):
            counts=verify_interactive_replay(replay)
            self.store.publish_replay_preview(self.job_id,{'summary':counts})
            events.append('interactive-ready')
        with patch('rig_pipeline.processing._worker',side_effect=stage):
            with self.assertRaisesRegex(RuntimeError,'Interrupted encoder'):
                publish_and_render(self.directory,prepared,world,{'publication_name':'preview','on_replay_ready':early},lambda *args:None)
        self.assertEqual(self.store.get(self.job_id)['review']['status'],'pending')

    def test_fast_mode_exposes_world_early_then_promotes_without_second_encode(self):
        self.store.mutate(self.job_id, lambda job:job['options'].update(quality='fast',traffic='ego_only'))
        job=self.store.get(self.job_id)
        prepared=self.directory/'prepared.json';prepared.write_text('{"warnings":[]}')
        video=self.replay.parent/'tesla-driving-world.mp4';poster=self.replay.parent/'poster.jpg'
        calls=[]
        def render(directory, prepared, world, options, emit):
            calls.append(options['publication_name'])
            options['on_replay_ready'](self.replay)
            self.assertEqual(self.client.get(self.base+'/preview/replay/').status_code,200)
            self.assertEqual(self.client.get(self.base+'/preview/artifacts/video.mp4').status_code,409)
            video.write_bytes(b'completed fixture movie');poster.write_bytes(b'poster')
            return {'video_path':video,'poster_path':poster,'replay_dir':self.replay}
        metadata=json.dumps({'format':{'duration':str(job['options']['duration_seconds'])},'streams':[{'width':1280,'height':720}]})
        providers=ModuleType('rig_pipeline.providers');providers.build_world=lambda *args,**kwargs:{}
        with patch('rig_pipeline.processing.prepare',return_value=prepared), \
             patch('rig_pipeline.processing.publish_and_render',side_effect=render), \
             patch.dict(sys.modules,{'rig_pipeline.providers':providers}), \
             patch('rig_pipeline.worker.subprocess.run',return_value=SimpleNamespace(stdout=metadata)):
            run_job(Settings(self.root,self.root),self.store,job)
        self.assertEqual(calls,['preview'])
        state=self.client.get(self.base).json()
        self.assertEqual(state['status'],'succeeded')
        self.assertEqual(state['review']['status'],'pending')
        self.assertIn('video_url',state['artifacts'])
        self.assertEqual(self.client.get(self.base+'/replay/').status_code,200)
        self.assertEqual(self.client.get(self.base+'/artifacts/video.mp4').content,b'completed fixture movie')

    def test_hybrid_worker_serves_final_geometry_during_encoder_then_keeps_failure_honest(self):
        # Drive the real job orchestration, publication callback, verifier, Store
        # and HTTP handlers. Only preparation/provider and expensive subprocesses
        # are replaced; the encoder observes the public state mid-flight.
        self.store.mutate(self.job_id, lambda job:job['options'].update(traffic='ego_only'))
        job=self.store.get(self.job_id)
        original_options=dict(job['options'])
        prepared=self.directory/'prepared.json';prepared.write_text('{"warnings":[]}')
        final_replay=self.directory/'artifacts/replay'
        calls=[]
        def stage(name, request, config, emit, cancel_event=None):
            calls.append(name)
            if name=='publish':
                shutil.copytree(self.replay, final_replay)
            else:
                self.assertEqual(calls,['publish','render'])
                state=self.client.get(self.base).json()
                self.assertEqual(state['status'],'running')
                self.assertEqual(state['review']['status'],'pending')
                self.assertEqual(state['options'],original_options)
                self.assertIn('replay_url',state['artifacts'])
                self.assertNotIn('video_url',state['artifacts'])
                self.assertEqual(self.client.get(self.base+'/replay/').text,'interactive world')
                self.assertEqual(self.client.get(self.base+'/replay/street.ply').content,b'field')
                self.assertEqual(self.client.get(self.base+'/replay/ego.glb').content,b'car')
                (final_replay.parent/'video.mp4').write_bytes(b'partial movie')
                (final_replay.parent/'private.json').write_text('private')
                (final_replay/'escape.json').symlink_to(final_replay.parent/'private.json')
                self.assertEqual(self.client.get(self.base+'/artifacts/video.mp4').status_code,409)
                self.assertEqual(self.client.get(self.base+'/replay/%2e%2e/private.json').status_code,404)
                self.assertEqual(self.client.get(self.base+'/replay/escape.json').status_code,404)
                self.assertEqual(self.client.post(self.base+'/review',json={'decision':'approved'}).status_code,409)
                raise RuntimeError('Encoder fixture interrupted')
        providers=ModuleType('rig_pipeline.providers')
        providers.build_world=lambda *a,**kw:{'ply_path':self.replay/'street.ply'}
        with patch('rig_pipeline.processing.prepare',return_value=prepared), \
             patch('rig_pipeline.processing._worker',side_effect=stage), \
             patch.dict(sys.modules,{'rig_pipeline.providers':providers}):
            with self.assertRaisesRegex(RuntimeError,'Encoder fixture interrupted'):
                run_job(Settings(self.root,self.root),self.store,job)
        ready=self.store.get(self.job_id)['final_replay']
        self.store.finish(self.job_id,'failed',error='Encoder fixture interrupted')
        self.assertEqual(self.client.get(self.base+'/replay/street.ply').content,b'field')
        self.assertEqual(self.client.get(self.base+'/artifacts/video.mp4').status_code,409)
        self.assertEqual(self.client.post(self.base+'/review',json={'decision':'approved'}).status_code,409)
        self.store.retry(self.job_id)
        self.store.publish_final_replay(self.job_id,{'interactive_elapsed_seconds':999})
        self.assertEqual(self.store.get(self.job_id)['final_replay'],ready)

    def test_hybrid_missing_asset_stops_before_movie_and_does_not_advertise_final(self):
        self.store.mutate(self.job_id,lambda job:job['options'].update(traffic='ego_only'))
        prepared=self.directory/'prepared.json';prepared.write_text('{"warnings":[]}')
        def stage(name,request,*args):
            self.assertEqual(name,'publish')
            shutil.copytree(self.replay,self.directory/'artifacts/replay')
            (self.directory/'artifacts/replay/ego.glb').unlink()
        providers=ModuleType('rig_pipeline.providers')
        providers.build_world=lambda *a,**kw:{'ply_path':self.replay/'street.ply'}
        with patch('rig_pipeline.processing.prepare',return_value=prepared), \
             patch('rig_pipeline.processing._worker',side_effect=stage), \
             patch.dict(sys.modules,{'rig_pipeline.providers':providers}):
            with self.assertRaisesRegex(ValueError,'asset is missing'):
                run_job(Settings(self.root,self.root),self.store,self.store.get(self.job_id))
        state=self.client.get(self.base).json()
        self.assertEqual(state['artifacts'],{})
        self.assertNotIn('final_replay',state)
        self.assertEqual(self.client.get(self.base+'/replay/').status_code,409)

    def test_resume_revokes_stale_final_readiness_before_any_publication_rewrite(self):
        self.store.mutate(self.job_id,lambda job:job['options'].update(traffic='ego_only'))
        final_replay=self.directory/'artifacts/replay'
        shutil.copytree(self.replay,final_replay)
        self.store.publish_final_replay(self.job_id,{'interactive_elapsed_seconds':1})
        self.store.finish(self.job_id,'failed',error='Encoder failed')
        self.store.retry(self.job_id);self.store.claim()
        self.assertEqual(self.client.get(self.base+'/replay/').status_code,200)
        prepared=self.directory/'prepared.json';prepared.write_text('{"warnings":[]}')
        def stage(name,request,*args):
            self.assertEqual(name,'publish')
            self.assertEqual(self.client.get(self.base+'/replay/').status_code,409)
            self.assertEqual(self.client.get(self.base).json()['artifacts'],{})
            (final_replay/'ego.glb').unlink()
            raise RuntimeError('Publication rewrite interrupted')
        providers=ModuleType('rig_pipeline.providers')
        providers.build_world=lambda *a,**kw:{'ply_path':self.replay/'street.ply'}
        with patch('rig_pipeline.processing.prepare',return_value=prepared), \
             patch('rig_pipeline.processing._worker',side_effect=stage), \
             patch.dict(sys.modules,{'rig_pipeline.providers':providers}):
            with self.assertRaisesRegex(RuntimeError,'rewrite interrupted'):
                run_job(Settings(self.root,self.root),self.store,self.store.get(self.job_id))
        self.assertEqual(self.client.get(self.base+'/replay/').status_code,409)


if __name__=='__main__': unittest.main()
