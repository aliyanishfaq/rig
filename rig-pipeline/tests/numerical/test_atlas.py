"""Numerical/private-provider tests; run with the reconstruction Python environment."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from scipy.spatial.transform import Rotation
from rig_pipeline.providers.client import AtlasClient, AtlasError, save, read, public_service_error, local_asset
from rig_pipeline.providers.geometry import CAMERAS, ATLAS_FROM_RIG, camera, crop, context_indices, target_cameras
from rig_pipeline.providers.spz import self_test
from rig_pipeline.providers.atlas import _posed, _cleanup_policy, _generation_inputs


class GeometryTests(unittest.TestCase):
    def test_crop_preserves_calibrated_ray(self):
        K = np.array([[600., 0, 315], [0, 602, 204], [0, 0, 1]])
        box, adjusted = crop(640, 416, K)
        pixel = np.array([390., 290., 1.])
        mapped = np.array([(pixel[0]-box[0])*1280/(box[2]-box[0]),
                           (pixel[1]-box[1])*720/(box[3]-box[1]), 1.])
        np.testing.assert_allclose(np.linalg.solve(K, pixel), np.linalg.solve(adjusted, mapped), atol=1e-12)

    def test_world_basis_preserves_rays_and_translation(self):
        pose = np.eye(4)
        pose[:3, :3] = Rotation.from_euler('xyz', [.1,.2,.8]).as_matrix()
        pose[:3, 3] = [83,-20,1.7]
        encoded = camera([[700,0,640],[0,700,360],[0,0,1]], pose)
        rotation = Rotation.from_quat(encoded['extrinsics']['quaternion']).as_matrix()
        center = np.array(encoded['extrinsics']['position'])
        ray = np.array([.2,-.1,4.])
        np.testing.assert_allclose(rotation @ ray + center, ATLAS_FROM_RIG @ (pose[:3,:3] @ ray + pose[:3,3]), atol=1e-12)

    def test_target_route_translation_and_turn_equivariance(self):
        actor = {'samples':[{'t':0,'position':[0,0,-.9],'yaw':0}, {'t':1,'position':[4,0,-.9],'yaw':.6}, {'t':2,'position':[7,3,-.9],'yaw':1.2}]}
        targets, receipt = target_cameras(actor)
        shift = np.array([120,33,-2.])
        angle = .7
        rot = Rotation.from_euler('z', angle).as_matrix()
        moved = {'samples':[dict(s,position=(rot@np.array(s['position'])+shift).tolist(),yaw=s['yaw']+angle) for s in actor['samples']]}
        other, other_receipt = target_cameras(moved)
        self.assertEqual(len(targets),32)
        for a,b in zip(receipt['targets'],other_receipt['targets']):
            pa,pb = np.array(a['rig_c2w']),np.array(b['rig_c2w'])
            np.testing.assert_allclose(pb[:3,3],rot@pa[:3,3]+shift,atol=1e-10)
            np.testing.assert_allclose(pb[:3,:3],rot@pa[:3,:3],atol=1e-10)
        self.assertAlmostEqual(receipt['route_length_m'],4+np.sqrt(18))

    def test_stationary_camera_coverage(self):
        targets,receipt = target_cameras({'samples':[{'t':t,'position':[70,40,-1],'yaw':.9} for t in [0,1,2]]})
        self.assertEqual(len(targets),32)
        self.assertEqual(receipt['route_length_m'],0)
        positions = np.array([r['ground_position'] for r in receipt['targets']])
        self.assertTrue(np.all(np.linalg.norm(positions-[70,40,-1],axis=1)<=1.001))

    def test_chase_targets_match_replay_body_offsets_and_vertical_fov(self):
        actor={'samples':[{'t':t,'position':[10+t*3,20,-1.2],'yaw':.7} for t in [0,1,2,3]]}
        targets,receipt=target_cameras(actor)
        self.assertEqual(receipt['version'],2)
        chase=[(target,row) for target,row in zip(targets,receipt['targets']) if row['role']=='chase']
        quarter=[row for row in receipt['targets'] if row['role']=='quarter_orbit']
        self.assertEqual(len(chase),4);self.assertEqual(len(quarter),4)
        rotation=Rotation.from_euler('z',.7).as_matrix()
        for target,row in chase:
            pose=np.asarray(row['rig_c2w']);body=np.asarray(row['ground_position'])
            np.testing.assert_allclose(pose[:3,3],body+rotation@np.array([-7.5,-.25,3.2]),atol=1e-12)
            ray=body+[0,0,.72]-pose[:3,3];ray/=np.linalg.norm(ray)
            np.testing.assert_allclose(pose[:3,2],ray,atol=1e-12)
            self.assertAlmostEqual(target['intrinsics']['fy'],720/(2*np.tan(np.radians(65/2))))
        for row in quarter:
            np.testing.assert_allclose(np.array(row['rig_c2w'])[:3,3],np.array(row['ground_position'])+rotation@np.array([.25,-7.5,3.2]),atol=1e-12)

    def test_contexts_use_camera_roles_not_input_order(self):
        views = [{'camera':c,'time_seconds':t,'id':f'{c}-{t}'} for c in reversed(CAMERAS) for t in [24,0,12]]
        chosen = [views[i]['id'] for i in context_indices(views)]
        self.assertEqual(chosen,['front-0','back-0']+[f'{c}-12' for c in CAMERAS]+['front-24','back-24'])
        views[0]['time_seconds']=12
        with self.assertRaises(AtlasError):context_indices(views)

    def test_reject_invalid_geometry(self):
        pose=np.eye(4);pose[0,0]=2
        with self.assertRaises(AtlasError):camera(np.eye(3),pose)
        with self.assertRaises(AtlasError):target_cameras({'samples':[{'t':0,'position':[0,0,0],'yaw':0}]*2})

    def test_occluded_last_right_anchors_keep_actual_middle_contexts(self):
        views = [{'camera':c,'time_seconds':t,'id':f'{c}-{t}'} for c in reversed(CAMERAS) for t in [24,0,12]
                 if not (c in ('right_pillar','right_repeater') and t == 24)]
        chosen = [views[i]['id'] for i in context_indices(views)]
        self.assertEqual(len(views),16)
        self.assertEqual(chosen,['front-0','back-0']+[f'{c}-12' for c in CAMERAS]+['front-24','back-24'])
        with self.assertRaises(AtlasError):context_indices([v for v in views if v['id'] != 'front-24'])
        full = [{'camera':c,'time_seconds':t,'id':f'{c}-{t}'} for c in CAMERAS for t in [0,12,24]]
        with self.assertRaises(AtlasError):context_indices([v for v in full if v['id'] != 'right_pillar-12'])

    def test_single_supported_side_middle_keeps_all_ten_contexts(self):
        views = [{'camera':c,'time_seconds':t,'id':f'{c}-{t}'} for c in CAMERAS for t in [0,12,24]
                 if not (c == 'right_repeater' and t != 12) and not (c == 'right_pillar' and t == 24)]
        self.assertEqual(len(views),15)
        selected = [views[i]['id'] for i in context_indices(views)]
        self.assertEqual(selected,['front-0','back-0']+[f'{c}-12' for c in CAMERAS]+['front-24','back-24'])
        with self.assertRaises(AtlasError):context_indices([v for v in views if v['id'] != 'right_repeater-12'])

    def test_spz_format_covariance_and_signed_coordinates(self):
        self_test()


class DurabilityTests(unittest.TestCase):
    def test_target_policy_upgrade_preserves_saved_old_generation(self):
        actor={'samples':[{'t':t,'position':[t*3,0,-1],'yaw':0} for t in [0,1,2]]}
        legacy,receipt=target_cameras(actor,policy_version=1)
        with tempfile.TemporaryDirectory() as folder:
            private=Path(folder)
            # Pre-v2 policy receipts had no explicit version.
            receipt.pop('version');save(private/'target-camera-policy.json',receipt)
            self.assertEqual(_generation_inputs(private,actor),legacy)
            sentinel=[{'camera':'immutable submitted targets'}]
            save(private/'atlas_generation/request.json',{'targetCameras':sentinel})
            self.assertEqual(_generation_inputs(private,actor),sentinel)

    def test_new_cleanup_policy_enhances_and_freezes_actual_request(self):
        with tempfile.TemporaryDirectory() as folder:
            private=Path(folder)
            policy=_cleanup_policy(private)
            self.assertTrue(policy['enhance_prompt']);self.assertEqual(policy['version'],2)
            with patch('rig_pipeline.providers.atlas.CLEANUP_PROMPT','future edited prompt'):
                self.assertEqual(_cleanup_policy(private),policy)

    def test_old_saved_cleanup_request_is_preserved_on_upgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            private=Path(folder)
            save(private/'atlas_cleanup/request.json',{'enhancePrompt':False,'prompt':'old exact request'})
            policy=_cleanup_policy(private)
            self.assertFalse(policy['enhance_prompt']);self.assertEqual(policy['version'],1)
            self.assertEqual(policy['requested_prompt'],'old exact request')

    def test_downloaded_depth_confidence_assets_become_api_references(self):
        # Live Atlas cleanup additionally returned a depth confidence PNG.
        frame = {'camera': {'test': 'same-camera'},
                 'imageAsset': {'assetId':'rgb','path':'rgb.jpg'},
                 'depth': {'depthAsset': {'assetId':'depth','path':'depth.exr'},
                           'confidenceAsset': {'assetId':'confidence','path':'confidence.png','url':'private-download'},
                           'maskAsset': None}}
        result = _posed(frame)
        self.assertEqual(result['depth'], {'depthAsset':{'assetId':'depth'},
                                          'confidenceAsset':{'assetId':'confidence'}, 'maskAsset':None})
        self.assertEqual(result['imageAsset'], {'assetId':'rgb'})
        self.assertNotIn('path',json.dumps(result));self.assertNotIn('private-download',json.dumps(result))

    def client(self, folder):
        client=object.__new__(AtlasClient)
        client.directory=Path(folder)
        client.schema={}
        client.progress=lambda *args:None
        client.poll_seconds=0
        client.submit_task=lambda task,request,stage,intent:client.cli(stage+'-submit',['tasks','run',task,'--request',str(client.directory/stage/'request.json'),'--idempotency-key',intent['idempotency_key'],'--timeout','60'])
        return client

    def test_resume_completed_operation_without_rebilling_or_retiming(self):
        with tempfile.TemporaryDirectory() as folder, patch('rig_pipeline.providers.client.validate_request'):
            client=self.client(folder);calls=[]
            def cli(label,args,timeout=90):
                calls.append(args)
                if args[:2]==['tasks','run']:return {'id':'op_test','done':True,'response':{}}
                if args[:2]==['operations','download']:
                    out=Path(args[args.index('--out')+1]);out.mkdir()
                    (out/'frame.png').write_bytes(b'frame')
                    save(out/'operation.json',{'id':'op_test','done':True,'response':{'asset':{'assetId':'a','path':'frame.png'}}})
                    return {'downloaded':1}
                raise AssertionError(args)
            client.cli=cli
            client.run('atlasGenerate',{'value':1},'generation')
            timing=read(Path(folder)/'generation/timing.json')
            count=len(calls)
            client.run('atlasGenerate',{'value':1},'generation')
            self.assertEqual(len(calls),count)
            self.assertEqual(read(Path(folder)/'generation/timing.json'),timing)
            with self.assertRaises(AtlasError):client.run('atlasGenerate',{'value':2},'generation')
            self.assertEqual(len(calls),count)

    def test_lost_submission_response_reuses_exact_idempotency_key(self):
        with tempfile.TemporaryDirectory() as folder, patch('rig_pipeline.providers.client.validate_request'):
            client=self.client(folder);keys=[]
            def interrupted(label,args,timeout=90):
                keys.append(args[args.index('--idempotency-key')+1]);raise AtlasError('Timed out')
            client.cli=interrupted
            for _ in range(2):
                with self.assertRaises(AtlasError):client.run('atlasGenerate',{'value':1},'generation')
            self.assertEqual(len(keys),2);self.assertEqual(keys[0],keys[1])

    def test_asset_path_escape_and_error_secret_sanitization(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(AtlasError):local_asset(folder,{'path':'../../private.env'})
        raw='secret-api-key https://example.com/signed?token=private CREDITS_UNAVAILABLE'
        message=public_service_error(raw)
        self.assertIn('credits',message)
        self.assertNotIn('secret',message);self.assertNotIn('http',message)

if __name__=='__main__':unittest.main()
