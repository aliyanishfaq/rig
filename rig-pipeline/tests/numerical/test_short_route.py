"""No-network scheduling, exact-field, cleanup and resume tests for new R9 jobs."""
from contextlib import ExitStack
from pathlib import Path
import copy
import tempfile
import threading
import unittest
from unittest.mock import patch
import numpy as np

from rig_pipeline.providers import atlas, composite, hybrid
from rig_pipeline.providers.blend import handover_policy, blend_worlds
from rig_pipeline.providers.client import AtlasError, digest, read, save
from rig_pipeline.providers.local import local_camera_bank
from rig_pipeline.recipes import EXPOSURE_STREET_RECIPE
from test_composite import banks, field


class ShortRouteTests(unittest.TestCase):
    def exercise(self, *, travel=13.5, quality='hybrid', ultra=False, identical=False,
                 abort_preview=False, legacy=False):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);prepared,primary,distance,cleaned,actor=banks(root,travel,identical)
            target=root if not ultra else root/'r9-base'
            seen=threading.Event();refining=threading.Event();stopped=threading.Event()
            cleanup_calls=[];route_calls=[];local_inputs=[];clean_inputs=[]
            _,_,expected_policy=local_camera_bank(primary,cleaned,actor)
            short=handover_policy(expected_policy)['full_local_field']
            if legacy:
                _,identity=atlas._input_identity(prepared,'draft')
                save(target/'provider-private/combined-input-identity.json',
                     {'version':2,'quality':quality,'prepared':identity,'street_recipe':EXPOSURE_STREET_RECIPE})
            class Client:
                def __init__(self,directory,progress):
                    self.directory=directory;directory.mkdir(parents=True,exist_ok=True)
                    self.progress=progress;self.cancel_event=None
            def cleanup(job,manifest,**kwargs):
                cleanup_calls.append(job)
                save(job/'provider-private/atlas_cleanup/outputs/operation.json',{'response':{'frames':cleaned}})
                return {'manifest':primary,'cleaned':cleaned,'actor':actor,'marker':'same cleanup payload'}
            def route(job,manifest,**kwargs):
                route_calls.append(kwargs)
                if legacy:
                    save(job/'provider-private/atlas_cleanup/outputs/operation.json',{'response':{'frames':cleaned}})
                    kwargs['_after_cleanup'](primary,cleaned,actor)
                else:
                    self.assertEqual(kwargs['_prepared_cleanup']['marker'],'same cleanup payload')
                    self.assertNotIn('_after_cleanup',kwargs)
                path=job/'world/street.ply';field(path,.1);save(path.with_name('receipt.json'),{})
                return {'ply_path':path,'receipt':path.with_name('receipt.json'),'warnings':[]}
            def generate(client,manifest,bank,vehicle,prompt):
                self.assertEqual(len(bank),18)
                contexts,targets,policy=local_camera_bank(manifest,bank,vehicle)
                local_inputs.append((manifest,contexts,targets))
                save(client.directory/'local-camera-policy.json',policy)
                return [],client.directory,policy
            def local(client,frames,directory,policy,prompt,refined=False):
                if refined:
                    refining.set()
                    while not seen.wait(.01):
                        if client.cancel_event.is_set():
                            stopped.set();raise AtlasError('cancelled test refinement')
                name='local-refined' if refined else 'local-draft'
                path=client.directory.parent/name/'street.ply'
                field(path,.4 if refined else .2);save(path.with_name('receipt.json'),{})
                return {'id':name,'name':name,'ply_path':path,'receipt':path.with_name('receipt.json')}
            def distance_cleanup(client,primary_bank,complete_cleaned,distance_bank):
                self.assertEqual(len(complete_cleaned),18)
                self.assertEqual(primary_bank,primary)
                clean_inputs.append(complete_cleaned)
                return cleaned
            def preview(value):
                self.assertTrue(refining.wait(2));self.assertTrue(value['is_preview'])
                if short and not legacy:
                    self.assertEqual(route_calls,[])
                    self.assertFalse(any(v['id'].endswith('route-draft') for v in value['variants']))
                if abort_preview:raise RuntimeError('controlled skipped-route preview failure')
                seen.set()
            with ExitStack() as stack:
                stack.enter_context(patch.object(atlas,'prepare_cleanup',side_effect=cleanup))
                stack.enter_context(patch.object(atlas,'build_world',side_effect=route))
                for module in (hybrid,composite):
                    stack.enter_context(patch.object(module,'AtlasClient',Client))
                    stack.enter_context(patch.object(module,'generate_local',side_effect=generate))
                    stack.enter_context(patch.object(module,'build_local_splats',side_effect=local))
                stack.enter_context(patch.object(composite,'clean_distance_bank',side_effect=distance_cleanup))
                stack.enter_context(patch('rig_pipeline.providers.appearance.match_source_exposure',side_effect=lambda result,*_:result))
                build=(lambda:composite.build_composite(root,prepared,quality=quality,progress=lambda*a:None,on_preview=preview)) if ultra else (
                    lambda:hybrid.build_combined(root,prepared,quality=quality,progress=lambda*a:None,
                                                on_preview=preview,street_recipe=EXPOSURE_STREET_RECIPE))
                if abort_preview:
                    with self.assertRaisesRegex(RuntimeError,'controlled skipped-route'):
                        build()
                    self.assertTrue(stopped.is_set())
                    self.assertEqual(route_calls,[])
                    self.assertTrue((target/'provider-private/preview-result.json').is_file())
                    return
                result=build()
                before=(len(cleanup_calls),len(route_calls),len(local_inputs))
                self.assertEqual(result,build())
                self.assertEqual(before,(len(cleanup_calls),len(route_calls),len(local_inputs)))
                self.assertEqual(len(route_calls),int(legacy or not short))
                self.assertEqual(len(cleanup_calls),int(not legacy))
                if not short and not legacy:
                    self.assertEqual(result['route_state'],'draft')
                identity=read(target/'provider-private/combined-input-identity.json')
                self.assertEqual(identity['version'],2 if legacy else 3)
                if short and not legacy:
                    self.assertEqual(result['route_state'],'skipped_unused_route')
                    self.assertFalse(any(v['id'].endswith('route-draft') for v in result['variants']))
                    decision=read(target/'provider-private/route-execution.json')
                    self.assertEqual(decision['omitted_stages'],['atlas_generation','atlas_splats'])
                    for label,local_name in [('combined-draft','local-draft')]+([('world','local-refined')] if quality=='hybrid' else []):
                        self.assertEqual(digest(target/label/'street.ply'),digest(target/local_name/'street.ply'))
                    if ultra:
                        self.assertEqual(read(result['receipt'])['refinement_states']['route'],'skipped_unused_route')
                        self.assertEqual(len(clean_inputs),int(not identical))
                        if not identical:
                            self.assertFalse(read(root/'provider-private/distance-blend-policy.json')['full_local_field'])
                    # An altered skip receipt invalidates both Standard and Ultra cached results.
                    changed=copy.deepcopy(decision);changed['status']='route_required'
                    save(target/'provider-private/route-execution.json',changed)
                    with self.assertRaisesRegex(AtlasError,'artifact changed|artifact.*missing'):
                        build()
                return

    def test_new_short_hybrid_draft_does_not_wait_for_a_route_and_resumes(self):self.exercise()
    def test_new_short_fast_uses_exact_local_bytes(self):self.exercise(quality='fast')
    def test_new_long_route_uses_shared_cleanup_once(self):self.exercise(travel=40.)
    def test_accepted_short_identity_keeps_original_route(self):self.exercise(legacy=True)
    def test_short_preview_failure_cancels_owned_refinement(self):self.exercise(abort_preview=True)
    def test_short_ultra_preserves_distance_blend_and_full_cleanup_callback(self):self.exercise(ultra=True)
    def test_short_ultra_identical_banks_reuse_base(self):self.exercise(ultra=True,identical=True)

    def test_exact_existing_policy_boundary_and_arclength(self):
        for length,expected in [(np.nextafter(24.,0),True),(24.,False),(np.nextafter(24.,np.inf),False)]:
            self.assertEqual(handover_policy({'route_length_m':length,'anchor_arclength_m':0.})['full_local_field'],expected)
        with tempfile.TemporaryDirectory() as folder:
            _,primary,_,cleaned,_=banks(Path(folder),travel=40.)
            # Closed path, zero displacement, long integrated route: must build route.
            actor={'samples':[{'t':0.,'position':[0,0,-1],'yaw':0.},
                              {'t':12.,'position':[20,0,-1],'yaw':np.pi},
                              {'t':24.,'position':[0,0,-1],'yaw':0.}]}
            _,_,policy=local_camera_bank(primary,cleaned,actor)
            self.assertEqual(policy['route_length_m'],40.)
            self.assertFalse(handover_policy(policy)['full_local_field'])

    def test_missing_identity_with_previous_requests_preserves_legacy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);private=root/'provider-private';private.mkdir()
            save(root/'route/provider-private/atlas_generation/request.json',{'previous':'accepted'})
            legacy={'version':2,'quality':'hybrid','prepared':{},'street_recipe':EXPOSURE_STREET_RECIPE}
            chosen,optimize=hybrid._execution_identity(root,private,legacy,EXPOSURE_STREET_RECIPE)
            self.assertFalse(optimize);self.assertEqual(chosen,legacy)

    def test_pinned_new_strategy_cannot_silently_change(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);private=root/'provider-private';private.mkdir()
            legacy={'version':2,'quality':'hybrid','prepared':{},'street_recipe':EXPOSURE_STREET_RECIPE}
            chosen,_=hybrid._execution_identity(root,private,legacy,EXPOSURE_STREET_RECIPE)
            chosen['route_strategy']='different';save(private/'combined-input-identity.json',chosen)
            with self.assertRaisesRegex(AtlasError,'inputs or quality changed'):
                hybrid._execution_identity(root,private,legacy,EXPOSURE_STREET_RECIPE)

    def test_local_only_materialization_matches_old_blend_exactly(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);route=root/'route.ply';local=root/'local.ply';field(route,.1);field(local,.8)
            policy=handover_policy({'route_length_m':13.5,'anchor_arclength_m':6.,'support_interval_arclength_m':[0,13.5]})
            actor={'samples':[{'t':0,'position':[0,0,-1]},{'t':24,'position':[13.5,0,-1]}]}
            old=blend_worlds(route,local,actor,policy,root/'old')
            skipped=root/'skip.json';save(skipped,{'status':'skipped_unused_route'})
            new=hybrid._local_only_world({'ply_path':local},policy,skipped,root/'new',name='Combined refined')
            self.assertEqual(digest(old['ply_path']),digest(new['ply_path']))
            self.assertEqual(new,hybrid._local_only_world({'ply_path':local},policy,skipped,root/'new',name='Combined refined'))


class SharedCleanupTests(unittest.TestCase):
    def test_cleanup_retains_all_eighteen_ordered_images_and_only_calls_chisel(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);prepared,manifest,_,_,_=banks(root,travel=13.5)
            calls=[]
            class Client:
                def __init__(self,directory,progress):self.directory=directory
                def upload_many(self,paths):
                    self.paths=list(paths)
                    return [{'assetId':f'asset-{i}'} for i in range(len(paths))]
                def run(self,task,request,stage):
                    calls.append((task,request,stage))
                    return {'response':{'frames':[{'camera':v['camera'],'imageAsset':v['imageAsset']} for v in request['targetFrames']]}},self.directory
            with patch.object(atlas,'AtlasClient',Client),patch.object(atlas,'check_frames',return_value={}),patch.object(atlas,'_cleanup_preservation',return_value={'views':[]}):
                result=atlas.prepare_cleanup(root/'route',prepared,progress=lambda*a:None)
            self.assertEqual(len(calls),1);task,request,stage=calls[0]
            self.assertEqual((task,stage),('atlasChisel','atlas_cleanup'))
            self.assertEqual(len(request['targetFrames']),18)
            self.assertEqual([v['imageAsset']['assetId'] for v in request['targetFrames']],[f'asset-{i*2}' for i in range(18)])
            self.assertEqual([v['maskAsset']['assetId'] for v in request['targetFrames']],[f'asset-{i*2+1}' for i in range(18)])
            self.assertEqual(request['prompt'],atlas.CLEANUP_PROMPT)
            self.assertEqual(request['modelParameters'],{'seed':42});self.assertTrue(request['enhancePrompt']);self.assertTrue(request['returnDepth'])
            self.assertEqual(result['manifest'],manifest)
            self.assertEqual(len(result['client'].paths),36)
            self.assertFalse((root/'route/provider-private/atlas_generation').exists())


if __name__=='__main__':unittest.main()
