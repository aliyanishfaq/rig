import copy
from contextlib import ExitStack
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from rig_pipeline.processing.anchor import select_middle, bind_witnesses
from rig_pipeline.providers import composite, hybrid
from rig_pipeline.providers.client import AtlasError, digest, read, save
from rig_pipeline.providers.geometry import CAMERAS, camera, pose_at_heading
from rig_pipeline.providers.local import local_camera_bank
from rig_pipeline.providers.spz import write_ply
from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE


def banks(root, travel=60., identical=False):
    source = root / 'source'; source.mkdir()
    actor = {'samples': [{'t': t, 'position': [travel * max(0., t-18)/6, 0, -1.], 'yaw': 0.}
                         for t in [0., 12., 18., 24.]]}
    if identical:
        actor = {'samples': [{'t': t, 'position': [travel*t/24, 0, -1.], 'yaw': 0.} for t in [0.,12.,24.]]}
    save(root/'actor.json', actor); save(root/'calibration.json', {'cameras': {}})
    sequence = {'cameras': {role: {'samples': [dict(sample_id=i, source_frame_index=i*4,
                    source_pts_seconds=i/8) for i in range(193)]} for role in CAMERAS}}
    selection = select_middle(actor, sequence, {r:(0.,'clock') for r in CAMERAS}, 0.)
    K = [[100,0,128],[0,100,72],[0,0,1]]
    def bank(spatial):
        views=[]
        for group,label in enumerate(('start','middle','end')):
            for i,role in enumerate(CAMERAS):
                tick=[0,selection['selected'][role]['tick'] if spatial else 96,192][group]
                t=tick/8; x=float(np.interp(t,[s['t'] for s in actor['samples']], [s['position'][0] for s in actor['samples']]))
                pose=pose_at_heading([x,i*.1,0],i*np.pi/3)
                image=source/f'{role}-{tick}.png'; mask=source/'keep.png'
                if not image.exists(): Image.new('RGB',(256,144),(tick%255,i*20,80)).save(image)
                if not mask.exists(): Image.new('L',(256,144),255).save(mask)
                view=dict(id=f'{role}-{tick}',camera=role,time_seconds=t,source_frame_index=tick*4,
                    source_pts_seconds=t,source_video_sha256='video-'+role,image_sha256=digest(image),
                    keep_mask_sha256=digest(mask),image_path=str(image),keep_mask_path=str(mask),
                    width=256,height=144,K=K,c2w=pose.tolist(),split='train')
                if spatial: view.update(source_tick=tick,anchor_role=label)
                views.append(view)
        result=dict(views=views,ego_actor_path=str(root/'actor.json'),render_calibration_path=str(root/'calibration.json'),
                    world_origin=[0,0,0],duration_seconds=24.,input_sha256={r:'video-'+r for r in CAMERAS})
        if spatial: result['anchor_selection']=bind_witnesses(selection, views)
        return result
    primary, distance = bank(False), bank(True)
    distance_path=root/'distance-anchor/prepared.json'; save(distance_path,distance)
    reuse=all(composite.source_key(a)==composite.source_key(b) for a,b in zip(primary['views'][6:12],distance['views'][6:12]))
    primary.update(distance_anchor_manifest_path=str(distance_path),distance_anchor_plan={'reuse_primary_neighborhood':reuse})
    prepared=root/'prepared.json';save(prepared,primary)
    cleaned=[{'camera':camera(K,v['c2w']), 'imageAsset':{'assetId':f'clean-{i}'}} for i,v in enumerate(primary['views'])]
    return prepared,primary,distance,cleaned,actor


def field(path, color):
    path.parent.mkdir(parents=True,exist_ok=True)
    xyz=np.array([[x,0,-1] for x in [0,10,24,30,60]],float); n=len(xyz)
    write_ply({'xyz':xyz,'alpha':np.full(n,.8),'color_sh0':np.full((n,3),color),
        'scales_log':np.full((n,3),-2.),'quaternion_xyzw':np.tile([0.,0.,0.,1.],(n,1))},path)


class BankTests(unittest.TestCase):
    def test_bank_contract_and_actual_exposure_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            _,primary,distance,_,_=banks(Path(folder))
            self.assertFalse(composite.validate_banks(primary,distance))
            changed=copy.deepcopy(distance);changed['world_origin'][0]=1
            with self.assertRaisesRegex(AtlasError,'origin'): composite.validate_banks(primary,changed)
            changed=copy.deepcopy(distance);changed['views'][0]['source_frame_index']+=1
            # The source witness guard rejects alteration before endpoint reuse.
            with self.assertRaises(AtlasError): composite.validate_banks(primary,changed)
            changed=copy.deepcopy(primary);changed['distance_anchor_plan']['reuse_primary_neighborhood']=True
            with self.assertRaisesRegex(AtlasError,'reuse plan'): composite.validate_banks(changed,distance)

    def test_cleanup_submits_only_six_distinct_middle_exposures(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);_,primary,distance,cleaned,_=banks(root)
            class Client:
                directory=root/'private'
                def upload_many(self,paths): return [{'assetId':str(i)} for i in range(len(paths))]
                def run(self,task,request,stage):
                    self.request=request
                    frames=[{'camera':f['camera'],'imageAsset':{'assetId':'new-'+str(i)}} for i,f in enumerate(request['targetFrames'])]
                    return {'response':{'frames':frames}},self.directory
            client=Client();client.directory.mkdir()
            with patch('rig_pipeline.providers.atlas._cleanup_policy',return_value={'requested_prompt':'street','enhance_prompt':False}), \
                 patch('rig_pipeline.providers.axes.check_frames',return_value={}), \
                 patch('rig_pipeline.providers.atlas._cleanup_preservation',return_value={}):
                result=composite.clean_distance_bank(client,primary,cleaned,distance)
            self.assertEqual(len(client.request['targetFrames']),6)
            self.assertEqual(result[:6],cleaned[:6]);self.assertEqual(result[12:],cleaned[12:])
            self.assertTrue(all(x['imageAsset']['assetId'].startswith('new-') for x in result[6:12]))
            self.assertEqual(read(client.directory/'cleanup-reuse-plan.json')['missing_indices'],list(range(6,12)))

    def test_later_policy_keeps_early_base_even_for_short_moving_route(self):
        from rig_pipeline.providers.blend import local_weights
        actor={'samples':[{'t':0.,'position':[0,0,-1]},{'t':1.,'position':[10,0,-1]}]}
        policy=composite.later_handover_policy({'route_length_m':10.,'anchor_arclength_m':5.})
        self.assertFalse(policy['full_local_field'])
        self.assertEqual(policy['handover_interval_arclength_m'],[-1.,5.])
        np.testing.assert_allclose(local_weights(np.array([[-2,0,-1],[2,0,-1],[6,0,-1]]),actor,policy),[0,.5,1])


class CompositeFlowTests(unittest.TestCase):
    def exercise(self, quality='hybrid', travel=60., identical=False, cached_base=False, abort_preview=False):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); prepared,primary,distance,cleaned,actor=banks(root,travel,identical)
            # Existing accepted Standard base stays on its v2 route contract.
            # New optimized short/long scheduling is covered independently.
            from rig_pipeline.providers.atlas import _input_identity
            _, identity = _input_identity(prepared, 'draft')
            save(root/'r9-base/provider-private/combined-input-identity.json',
                 {'version':2,'quality':quality,'prepared':identity,'street_recipe':EXPOSURE_STREET_RECIPE})
            reuse=primary['distance_anchor_plan']['reuse_primary_neighborhood']
            seen=threading.Event(); refining={'r9':threading.Event(),'distance':threading.Event()}; caller=threading.get_ident()
            stopped={'r9':threading.Event(),'distance':threading.Event()}
            calls=[]; field_calls=[]; exposure_calls=[]; blend_calls=[]
            class Client:
                def __init__(self,directory,progress):
                    self.directory=directory;directory.mkdir(parents=True,exist_ok=True);self.progress=progress;self.cancel_event=None
            def route(job,manifest,**kwargs):
                calls.append(('route',job))
                path=job/'world/street.ply';field(path,.1);receipt=path.with_name('receipt.json');save(receipt,{})
                save(job/'provider-private/atlas_cleanup/outputs/operation.json',{'response':{'frames':cleaned}})
                kwargs['_after_cleanup'](primary,cleaned,actor)
                return {'ply_path':path,'receipt':receipt,'warnings':[]}
            def generate(client,manifest,bank,vehicle,prompt):
                branch='distance' if client.directory.parent.name=='distance' else 'r9'
                calls.append(('generate-'+branch,client.directory))
                _,_,policy=local_camera_bank(manifest,bank,vehicle)
                save(client.directory/'local-camera-policy.json',policy)
                return [],client.directory,policy
            def local(client,frames,directory,policy,prompt,refined=False):
                branch='distance' if client.directory.parent.name=='distance' else 'r9'
                field_calls.append((branch,refined))
                if refined:
                    refining[branch].set()
                    if not cached_base or branch=='distance':
                        while not seen.wait(.01):
                            if client.cancel_event.is_set():
                                stopped[branch].set();raise AtlasError('cancelled test refinement')
                name='local-refined' if refined else 'local-draft'
                path=client.directory.parent/name/'street.ply';field(path,(.4 if refined else .2)+(0.1 if branch=='distance' else 0))
                receipt=path.with_name('receipt.json');save(receipt,{})
                return {'id':name,'name':name,'ply_path':path,'receipt':receipt}
            def exposure(result,manifest,policy,output):
                exposure_calls.append(output.name)
                return result
            real_blend=composite.blend_worlds
            def blend(a,b,vehicle,policy,output,**kwargs):
                blend_calls.append((Path(a),Path(b),copy.deepcopy(policy),Path(output)))
                return real_blend(a,b,vehicle,policy,output,**kwargs)
            def preview(value):
                self.assertEqual(threading.get_ident(),caller)
                self.assertTrue(value['is_preview']);self.assertEqual(value['field_quality'],'draft')
                self.assertTrue(refining['r9'].wait(2))
                if not reuse: self.assertTrue(refining['distance'].wait(2))
                if abort_preview: raise RuntimeError('controlled preview failure')
                seen.set()
            with ExitStack() as stack:
                stack.enter_context(patch('rig_pipeline.providers.atlas.build_world',side_effect=route))
                stack.enter_context(patch.object(hybrid,'AtlasClient',Client))
                stack.enter_context(patch.object(composite,'AtlasClient',Client))
                stack.enter_context(patch.object(hybrid,'generate_local',side_effect=generate))
                stack.enter_context(patch.object(composite,'generate_local',side_effect=generate))
                stack.enter_context(patch.object(hybrid,'build_local_splats',side_effect=local))
                stack.enter_context(patch.object(composite,'build_local_splats',side_effect=local))
                stack.enter_context(patch('rig_pipeline.providers.appearance.match_source_exposure',side_effect=exposure))
                clean=stack.enter_context(patch.object(composite,'clean_distance_bank',return_value=cleaned))
                stack.enter_context(patch.object(composite,'blend_worlds',side_effect=blend))
                if cached_base:
                    hybrid.build_combined(root/'r9-base',prepared,quality='hybrid',progress=lambda*a:None,
                        on_preview=lambda _:None,street_recipe=EXPOSURE_STREET_RECIPE)
                if abort_preview:
                    with self.assertRaisesRegex(RuntimeError,'controlled preview failure'):
                        composite.build_composite(root,prepared,quality=quality,progress=lambda*a:None,on_preview=preview)
                    self.assertTrue(stopped['r9'].is_set());self.assertTrue(stopped['distance'].is_set())
                    self.assertTrue((root/'r9-base/provider-private/preview-result.json').is_file())
                    self.assertTrue((root/'provider-private/preview-result.json').is_file())
                    self.assertFalse((root/'provider-private/composite-result.json').exists())
                    return
                result=composite.build_composite(root,prepared,quality=quality,progress=lambda*a:None,on_preview=preview)
                before=(len(calls),len(field_calls))
                restored=composite.build_composite(root,prepared,quality=quality,progress=lambda*a:None,on_preview=lambda _:self.fail('replayed preview'))
                self.assertEqual(result,restored);self.assertEqual(before,(len(calls),len(field_calls)))
                self.assertEqual(sum(k=='route' for k,_ in calls),1)
                self.assertEqual(sum(k=='generate-distance' for k,_ in calls),0 if reuse else 1)
                self.assertEqual(clean.call_count,0 if reuse else 1)
                self.assertEqual(result['field_quality'],'refined' if quality=='hybrid' else 'draft')
                self.assertFalse(result['is_preview'])
                receipt=read(result['receipt'])
                self.assertEqual(receipt['street_recipe'],COMPOSITE_STREET_RECIPE)
                self.assertEqual(receipt['refinement_states']['route'],'draft')
                if not reuse:
                    self.assertEqual(len(blend_calls),2 if quality=='hybrid' else 1)
                    expected=read(root/'r9-base/provider-private/preview-result.json')['ply_path']
                    self.assertEqual(str(blend_calls[0][0]),expected)
                    if quality=='hybrid':
                        expected=read(root/'r9-base/provider-private/combined-result.json')['ply_path']
                        self.assertEqual(str(blend_calls[-1][0]),expected)
                        self.assertIn('distance_refined',exposure_calls)
                        self.assertIn('middle_refined',exposure_calls)
                else:
                    self.assertEqual(len(blend_calls),0)
                changed=read(prepared);changed['views'][6]['image_sha256']='wrong';save(prepared,changed)
                with self.assertRaisesRegex(AtlasError,'photograph or mask changed'):
                    composite.build_composite(root,prepared,quality=quality,progress=lambda*a:None)

    def test_parallel_refined_branches_emit_draft_then_full_refined_composition(self): self.exercise()
    def test_fast_uses_only_drafts(self): self.exercise(quality='fast')
    def test_cached_refined_r9_resumes_using_its_saved_draft_preview(self): self.exercise(cached_base=True)
    def test_stationary_and_subthreshold_travel_reuse_primary_without_extra_models(self):
        for travel in [0.,.2]:
            with self.subTest(travel=travel): self.exercise(travel=travel,identical=True)
    def test_identical_actual_banks_on_moving_route_reuse_primary(self): self.exercise(identical=True)
    def test_preview_callback_failure_cancels_both_refinements_and_retains_drafts(self): self.exercise(abort_preview=True)

    def test_distance_failure_cancels_and_joins_owned_base_branch(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);prepared,primary,_,cleaned,actor=banks(root);stopped=threading.Event()
            def base(*args,**kwargs):
                kwargs['_after_cleanup'](primary,cleaned,actor)
                if kwargs['_cancel_event'].wait(2):
                    stopped.set();raise AtlasError('cancelled base')
                self.fail('Base branch was not cancelled')
            class Client:
                def __init__(self,directory,progress): self.directory=directory
            with patch.object(hybrid,'build_combined',side_effect=base), \
                 patch.object(composite,'AtlasClient',Client), \
                 patch.object(composite,'clean_distance_bank',side_effect=RuntimeError('controlled distance failure')):
                with self.assertRaisesRegex(RuntimeError,'controlled distance failure'):
                    composite.build_composite(root,prepared,quality='hybrid',progress=lambda*a:None)
            self.assertTrue(stopped.is_set())

    def test_dispatch_and_refined_base_guard(self):
        with patch.object(composite,'build_composite',return_value={'test':'dispatch'}) as build:
            self.assertEqual(hybrid.build_combined(Path('/job'),Path('/manifest'),quality='hybrid',
                progress=lambda*a:None,street_recipe=COMPOSITE_STREET_RECIPE),{'test':'dispatch'})
            build.assert_called_once()
        with self.assertRaisesRegex(AtlasError,'complete refined R9'):
            composite.require_refined_base({'quality':'hybrid','is_preview':False,'variants':[]})


if __name__=='__main__': unittest.main()
