"""Source/pose and reuse guarantees for temporal R9 plus a distance bank."""
import copy
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from types import ModuleType

import numpy as np

from rig_pipeline.processing import configuration
from rig_pipeline.processing.anchor import (CAMERAS, bind_witnesses, composite_plan,
    composite_selection, plans, source_identity)
from rig_pipeline.processing.worker import camera_bank, source_views, cached, receipt
from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE, EXPOSURE_STREET_RECIPE


def fixture(root, stationary=False, uniform=False):
    phases = (0, .08, -.08, .04, -.04, .10)
    sequence = {'cameras': {role: {'samples': [
        {'sample_id': tick, 'source_frame_index': tick*4+i, 'source_pts_seconds': 100+tick/8+phases[i]}
        for tick in range(194)]} for i, role in enumerate(CAMERAS)}}
    offsets = {role: (0., 'measured clock') for role in CAMERAS}
    actor = {'samples': [{'t': float(t), 'position': [0. if stationary else float(t) if uniform else max(0.,t-18)*10,0,0]}
                         for t in np.arange(193)/8]}
    selection = composite_selection(actor, sequence, offsets, 100, [0,96,192])
    temporal = {role: {'context_ticks': [0,96,192], 'target_ticks': []} for role in CAMERAS}
    spatial = plans(selection, 192)
    cameras = {}
    hashes = {role: 'this-upload-'+role for role in CAMERAS}
    for i, role in enumerate(CAMERAS):
        folder = root/'inputs'/role; folder.mkdir(parents=True)
        (root/f'valid-{role}.png').write_bytes(b'valid-lens')
        rows = []
        for tick in sorted(set(temporal[role]['context_ticks']+spatial[role]['context_ticks'])):
            source = sequence['cameras'][role]['samples'][tick]
            actual = source['source_pts_seconds']-100
            pose = np.eye(4); pose[:3,3] = [max(0., actual-18)*10, i*.2, .65]
            rows.append({'tick':tick,'t':actual,'source_frame':source['source_frame_index'],'c2w':pose.tolist()})
            (folder/f'{tick:03}.jpg').write_bytes(f'uploaded-{role}-{tick}'.encode())
        cameras[role] = {'K': [[700,0,320],[0,700,208],[0,0,1]], 'frames':rows}
    common = dict(fingerprint='new-job', input_sha256=hashes,world_origin=[.15,.1,.65],
                  coordinate_frame='metres',duration_seconds=24.,offset_seconds=4.,
                  render_calibration_path='/new-job/render.json',ego_actor_path='/new-job/actor.json',ego_asset_path='/assets/ego.glb')
    primary = dict(common, views=source_views({'cameras':camera_bank(cameras,temporal)},sequence,temporal,root,hashes)[0])
    distance = dict(common, views=source_views({'cameras':camera_bank(cameras,spatial)},sequence,spatial,root,hashes,witnessed=True)[0])
    distance['anchor_selection'] = bind_witnesses(selection,distance['views'])
    return primary,distance,sequence,offsets,actor,cameras,temporal


class CompositePreparationTests(unittest.TestCase):
    def test_prepare_composite_primary_equals_explicit_r9_preparation(self):
        # Exercise the actual worker orchestration and production calibration /
        # ego export. Only video decoding and lens rectification are substitutes;
        # the source clock, bank selection and shared-origin math stay real.
        from rig_pipeline.processing.worker import prepare, save
        def module(name, **values):
            result=ModuleType(name);result.__dict__.update(values);return result
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            _,_,meta,offsets,_,_,_=fixture(root/'source')
            mounts={}
            for i,role in enumerate(CAMERAS):
                mounts[role]=np.eye(4);mounts[role][:3,3]=[i*.1,i*.07,.65]
            class Motion:
                def __init__(self, _):self.start=100.;self.offsets=offsets
                def pose(self,t):
                    result=np.eye(4);result[0,3]=max(0.,t-18)*10;return result
                def diagnostics(self,_):return {'test':'known metric motion'}
            def extract(event,segment,clips,offset,duration,hz,width,destination):
                save(destination/'sequence.json',meta)
            def rectify(role,details,lens,mount,motion,plan,source,archive):
                (archive/'inputs'/role).mkdir(parents=True)
                (archive/f'valid-{role}.png').write_bytes(b'valid')
                rows=[]
                for tick in plan['context_ticks']:
                    row=next(r for r in details['samples'] if r['sample_id']==tick)
                    actual=row['source_pts_seconds']-motion.start
                    (archive/'inputs'/role/f'{tick:03}.jpg').write_bytes(f'{role}-{row["source_frame_index"]}'.encode())
                    rows.append({'tick':tick,'seconds':actual,'source_frame':row['source_frame_index'],
                                 'c2w':(motion.pose(actual)@mount).tolist()})
                return role,{'K':[[700,0,320],[0,700,208],[0,0,1]],'mount':mount.tolist(),'frames':rows}
            extracted=Mock(side_effect=extract);rectified=Mock(side_effect=rectify)
            modules={'pycolmap':module('pycolmap',Reconstruction=lambda _:object()),
                     'cross_clip.prepare':module('cross_clip.prepare',load_lenses=lambda _:{r:None for r in CAMERAS}),
                     'drive_replay.reconstruct':module('drive_replay.reconstruct',supplied_clips=lambda *a:({'id':'upload'},{'id':'segment'},{})),
                     'drive_replay.geometry':module('drive_replay.geometry',Motion=Motion,mounting_poses=lambda _:mounts),
                     'drive_replay.prepare':module('drive_replay.prepare',camera_frames=rectified),
                     'prepare_sequence':module('prepare_sequence',prepare=extracted)}
            asset=root/'ego.glb';asset.write_bytes(b'same licensed asset')
            common={'configuration':{'duration_seconds':24.,'offset_seconds':4.,'lenses':'fixed-lenses','mounts':'fixed-mounts','ego_asset':str(asset)},
                    'inputs':{r:str(root/(r+'.mp4')) for r in CAMERAS},'input_sha256':{r:'new-upload-'+r for r in CAMERAS}}
            for recipe,name in ((EXPOSURE_STREET_RECIPE,'r9'),(COMPOSITE_STREET_RECIPE,'composite')):
                request=copy.deepcopy(common);request.update(work=str(root/name),fingerprint=recipe)
                request['configuration']['street_recipe']=recipe
                (root/name).mkdir()
                with patch.dict('sys.modules',modules):prepare(request)
            self.assertEqual(extracted.call_count,2)
            self.assertEqual(rectified.call_count,12)
            old=json.loads((root/'r9/unmasked.json').read_text())
            new=json.loads((root/'composite/unmasked.json').read_text())
            for left,right in zip(old['views'],new['views']):
                self.assertEqual({k:v for k,v in left.items() if k not in ('image_path','valid_mask_path')},
                                 {k:v for k,v in right.items() if k not in ('image_path','valid_mask_path')})
            for name in ('photo-calibration.json','render-calibration.json'):
                self.assertEqual(json.loads((root/'r9'/name).read_text()),json.loads((root/'composite'/name).read_text()))
            self.assertEqual(json.loads((root/'r9/ego/actor.json').read_text()),json.loads((root/'composite/ego/actor.json').read_text()))
            self.assertNotIn('anchor_selection',new)
            distance=json.loads((root/'composite/distance-anchor/unmasked.json').read_text())
            self.assertEqual(new['world_origin'],distance['world_origin'])
            self.assertEqual(new['render_calibration_path'],distance['render_calibration_path'])
            self.assertEqual(new['input_sha256'],distance['input_sha256'])
            record=json.loads((root/'composite/prepare-stage.json').read_text())
            recorded={row['path'] for row in record['outputs']}
            self.assertIn(str((root/'composite/distance-anchor/unmasked.json').resolve()),recorded)
            self.assertIn(str((root/'composite/distance-anchor/anchor-selection.json').resolve()),recorded)

    def test_primary_is_exact_temporal_bank_with_unchanged_actual_poses(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            primary,distance,sequence,_,_,cameras,temporal=fixture(root)
            # Independently enumerate the old R9 temporal recipe, preserving its
            # field names/order/real source values. Extras must not leak into it.
            expected=[]
            for tick in (0,96,192):
                for role in CAMERAS:
                    view=next(v for v in primary['views'] if v['id']==f'{tick:03}-{role}')
                    frame=next(f for f in cameras[role]['frames'] if f['tick']==tick)
                    row=sequence['cameras'][role]['samples'][tick]
                    self.assertEqual(view['time_seconds'],row['source_pts_seconds']-100)
                    self.assertEqual(view['source_frame_index'],row['source_frame_index'])
                    self.assertEqual(view['c2w'],frame['c2w'])
                    self.assertNotIn('anchor_role',view); self.assertNotIn('source_tick',view)
                    expected.append(view)
            self.assertEqual(primary['views'],expected)
            self.assertNotIn('anchor_selection',primary)
            filtered=camera_bank(cameras,temporal)
            self.assertTrue(all([f['tick'] for f in c['frames']]==[0,96,192] for c in filtered.values()))
            plan=composite_plan(primary,distance)
            self.assertFalse(plan['reuse_primary_neighborhood'])
            self.assertEqual(plan['distinct_middle_exposures'],6)
            self.assertEqual(distance['anchor_selection']['target_time_seconds'],21.)
            for view in distance['views'][6:12]:
                role=view['camera']; row=sequence['cameras'][role]['samples'][view['source_tick']]
                self.assertEqual(view['time_seconds'],row['source_pts_seconds']-100)
                self.assertEqual(view['c2w'][0][3],max(0.,view['time_seconds']-18)*10)
            for old,new in zip(primary['views'][:6]+primary['views'][12:],distance['views'][:6]+distance['views'][12:]):
                self.assertEqual(source_identity(old),source_identity(new))
                self.assertEqual(old['image_path'],new['image_path'])

    def test_stationary_reuses_actual_temporal_frames_even_with_clock_phases(self):
        with tempfile.TemporaryDirectory() as folder:
            primary,distance,*_=fixture(Path(folder),stationary=True)
            plan=composite_plan(primary,distance)
            self.assertTrue(plan['reuse_primary_neighborhood'])
            self.assertEqual(plan['reason'],'stationary_actual_temporal_middle')
            self.assertEqual(plan['distinct_middle_exposures'],0)
            for old,new in zip(primary['views'],distance['views']):
                self.assertEqual(source_identity(old),source_identity(new))
                self.assertEqual(old['image_path'],new['image_path'])
            self.assertEqual(distance['views'][7]['source_tick'],96)
            self.assertAlmostEqual(distance['views'][7]['time_seconds'],12.08)

    def test_identical_moving_bank_can_reuse_but_partial_identity_cannot(self):
        with tempfile.TemporaryDirectory() as folder:
            primary,distance,sequence,offsets,actor,_,_=fixture(Path(folder),uniform=True)
            # Some phased cameras choose a neighboring actual exposure: mere
            # proximity to the same target time does not qualify for reuse.
            self.assertFalse(composite_plan(primary,distance)['reuse_primary_neighborhood'])
            sequence=copy.deepcopy(sequence)
            for role in CAMERAS:
                for row in sequence['cameras'][role]['samples']: row['source_pts_seconds']=100+row['sample_id']/8
            selected=composite_selection(actor,sequence,offsets,100,[0,96,192])
            self.assertTrue(all(row['tick']==96 for row in selected['selected'].values()))
            primary2=copy.deepcopy(primary);distance2=copy.deepcopy(distance)
            distance2['views']=copy.deepcopy(primary2['views'])
            for group in range(3):
                for view in distance2['views'][group*6:(group+1)*6]:
                    tick=(0,96,192)[group]
                    view.update(anchor_role=('start','middle','end')[group],source_tick=tick)
                    if group==1:
                        chosen=distance2['anchor_selection']['selected'][view['camera']]
                        chosen.update(tick=tick,source_frame_index=view['source_frame_index'],
                            source_pts_seconds=view['source_pts_seconds'],actual_time_seconds=view['time_seconds'])
            distance2['anchor_selection']=bind_witnesses(distance2['anchor_selection'],distance2['views'])
            self.assertEqual(composite_plan(primary2,distance2)['reason'],'identical_actual_middle_bank')

    def test_endpoint_pose_source_or_origin_tampering_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            primary,distance,*_=fixture(Path(folder))
            mutations=[lambda d:d['world_origin'].__setitem__(0,9),
                       lambda d:d['views'][0].update(source_video_sha256='old-job'),
                       lambda d:d['views'][0]['c2w'][0].__setitem__(3,999),
                       lambda d:d.update(ego_actor_path='/old-job/actor.json')]
            for mutate in mutations:
                bad=copy.deepcopy(distance);mutate(bad)
                with self.assertRaises(ValueError):composite_plan(primary,bad)

    def test_mask_identity_is_required_before_stationary_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            primary,distance,*_=fixture(Path(folder),stationary=True)
            for old,new in zip(primary['views'],distance['views']):
                old['keep_mask_sha256']=new['keep_mask_sha256']='mask-'+old['id']
            self.assertTrue(composite_plan(primary,distance,masked=True)['masked_source_identities_verified'])
            distance['views'][6]['keep_mask_sha256']='different-mask'
            with self.assertRaisesRegex(ValueError,'Stationary'):composite_plan(primary,distance,masked=True)

    def test_reserved_stationary_middle_is_not_silently_reintroduced(self):
        with tempfile.TemporaryDirectory() as folder:
            _,_,sequence,offsets,actor,_,_=fixture(Path(folder),stationary=True)
            with self.assertRaisesRegex(ValueError,'reserved'):
                composite_selection(actor,sequence,offsets,100,[0,96,192],reserved_ticks=[96])

    def test_reserved_temporal_middle_or_its_duplicate_rejects_moving_composite(self):
        with tempfile.TemporaryDirectory() as folder:
            _,_,sequence,offsets,actor,_,_=fixture(Path(folder))
            with self.assertRaisesRegex(ValueError,'reserved source exposure'):
                composite_selection(actor,sequence,offsets,100,[0,96,192],reserved_ticks=[96])
            sequence['cameras']['back']['samples'][95]['source_frame_index']=sequence['cameras']['back']['samples'][96]['source_frame_index']
            with self.assertRaisesRegex(ValueError,'reserved source exposure'):
                composite_selection(actor,sequence,offsets,100,[0,96,192],reserved_ticks=[95])

    def test_configuration_and_receipts_include_separate_bank(self):
        old=configuration();new=configuration({'street_recipe':COMPOSITE_STREET_RECIPE})
        self.assertEqual({k:v for k,v in new.items() if k not in ('street_recipe','anchor_reserved_ticks')},old)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'distance-prepared.json';path.write_text('{}')
            stage=Path(folder)/'stage.json';receipt(stage,'fingerprint',[path],time.monotonic())
            self.assertTrue(cached(stage,'fingerprint'))
            path.write_text('{"views":[]}')
            with self.assertRaisesRegex(ValueError,'output changed'):cached(stage,'fingerprint')
            with self.assertRaisesRegex(ValueError,'fingerprint changed'):cached(stage,'other')

    def test_mask_worker_uses_24_unique_masks_and_checkpoints_both_banks(self):
        from PIL import Image
        from rig_pipeline.processing import masking
        from rig_pipeline.processing.worker import masks, save, digest
        def module(name, **values):
            result=ModuleType(name);result.__dict__.update(values);return result
        for stationary, expected in ((False,24),(True,18)):
            with self.subTest(stationary=stationary), tempfile.TemporaryDirectory() as folder:
                work=Path(folder); primary,distance,*_=fixture(work/'calibrated',stationary=stationary)
                seen=set()
                for bank in (primary,distance):
                    for view in bank['views']:
                        if view['image_path'] not in seen:
                            Image.new('RGB',(640,416),(65,100,80)).save(view['image_path'])
                            seen.add(view['image_path'])
                        Image.new('L',(640,416),255).save(view['valid_mask_path'])
                        view['image_sha256']=digest(view['image_path'])
                distance['anchor_selection']=bind_witnesses(distance['anchor_selection'],distance['views'])
                distance_work=work/'distance-anchor'
                primary['distance_anchor_manifest_path']=str((distance_work/'prepared.json').resolve())
                primary['distance_anchor_plan']=composite_plan(primary,distance)
                photo=work/'photo-calibration.json'
                save(photo,{'cameras':{role:{'mount':np.eye(4).tolist(),'K':np.eye(3).tolist()} for role in CAMERAS}})
                primary['photo_calibration_path']=str(photo)
                save(work/'unmasked.json',primary);save(distance_work/'unmasked.json',distance)
                detector=Mock(return_value=[{'labels':[],'scores':[],'boxes':[],'masks':[]}])
                modules={'torch':module('torch',set_num_threads=lambda _:None,inference_mode=nullcontext),
                         'trimesh':module('trimesh',load=lambda *a,**k:None),
                         'torchvision.transforms.functional':module('torchvision.transforms.functional',to_tensor=lambda image:image),
                         'drive_replay.perception':module('drive_replay.perception',vehicle_model=lambda _:detector),
                         'masking':masking}
                request={'work':str(work),'fingerprint':'new-job','configuration':{
                    'street_recipe':COMPOSITE_STREET_RECIPE,'ego_asset':'common-ego.glb'}}
                with patch.dict('sys.modules',modules), patch.object(masking,'ego_body_mask',return_value=np.zeros((416,640),bool)):
                    masks(request)
                self.assertEqual(detector.call_count,expected)
                prepared=json.loads((work/'prepared.json').read_text())
                additional=json.loads((distance_work/'prepared.json').read_text())
                self.assertTrue(prepared['distance_anchor_plan']['masked_source_identities_verified'])
                self.assertEqual(prepared['distance_anchor_plan']['reuse_primary_neighborhood'],stationary)
                self.assertEqual(len(prepared['views']),18);self.assertEqual(len(additional['views']),18)
                self.assertEqual(additional['anchor_selection'],distance['anchor_selection'])
                for old,new in zip(prepared['views'][:6]+prepared['views'][12:],additional['views'][:6]+additional['views'][12:]):
                    self.assertEqual(old['keep_mask_path'],new['keep_mask_path'])
                    self.assertEqual(old['keep_mask_sha256'],new['keep_mask_sha256'])
                stage=work/'masks-stage.json';record=json.loads(stage.read_text())
                recorded={row['path'] for row in record['outputs']}
                self.assertTrue({str((p/name).resolve()) for p in (work,distance_work)
                                 for name in ('prepared.json','mask-inventory.json')} <= recorded)
                self.assertEqual(record['unique_source_masks'],expected)
                self.assertEqual(len(list((work/'masks').glob('*.png'))),expected)
                self.assertTrue(cached(stage,'new-job'))
                save(distance_work/'prepared.json',{})
                with self.assertRaisesRegex(ValueError,'output changed'):cached(stage,'new-job')


if __name__=='__main__':unittest.main()
