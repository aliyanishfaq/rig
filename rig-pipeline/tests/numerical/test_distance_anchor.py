import copy
import unittest

import numpy as np

from rig_pipeline.processing import configuration
from rig_pipeline.processing.anchor import CAMERAS, select_middle, plans, bind_witnesses
from rig_pipeline.providers.client import AtlasError
from rig_pipeline.providers.geometry import camera, context_indices, manifest_context_indices, pose_at_heading
from rig_pipeline.providers.local import local_camera_bank
from rig_pipeline.recipes import COMPOSITE_STREET_RECIPE


def sequence(phases=(0, .08, -.08, .04, -.04, .10)):
    return {'cameras': {role: {'samples': [
        {'sample_id': tick, 'source_frame_index': tick*4+i, 'source_pts_seconds': 100+tick/8+phases[i]}
        for tick in range(194)]} for i,role in enumerate(CAMERAS)}}


OFFSETS = {role: (0., 'test clock') for role in CAMERAS}


def stopped_then_moving():
    return {'samples': [{'t':t, 'position':[max(0., t-18)*10,0,0], 'yaw':0.}
                        for t in np.arange(193)/8]}


def spatial_bank():
    raw=sequence(); vehicle=stopped_then_moving()
    selection=select_middle(vehicle,raw,OFFSETS,100)
    per_camera=plans(selection,192); views=[];clean=[]
    K=[[700,0,640],[0,700,360],[0,0,1]]
    for group,label in enumerate(('start','middle','end')):
        for i,role in enumerate(CAMERAS):
            tick=per_camera[role]['context_ticks'][group];row=raw['cameras'][role]['samples'][tick]
            actual=row['source_pts_seconds']-100
            # Deliberately use actual exposure time in the pose, never 12s/21s.
            pose=pose_at_heading([max(0.,actual-18)*10, i*.2, .65],i*np.pi/3)
            identifier=f'{tick:03}-{role}'
            views.append(dict(id=identifier,camera=role,anchor_role=label,source_tick=tick,
                source_frame_index=row['source_frame_index'],source_pts_seconds=row['source_pts_seconds'],
                time_seconds=actual,image_sha256=f'image-{role}-{tick}',K=K,c2w=pose.tolist(),split='train'))
            clean.append({'camera':camera(K,pose),'imageAsset':{'assetId':identifier},
                'depth':{'depthAsset':{'assetId':'depth-'+identifier},'confidenceAsset':{'assetId':'confidence-'+identifier}}})
    return {'views':views,'anchor_selection':bind_witnesses(selection,views)},clean,vehicle


class DistanceAnchorTests(unittest.TestCase):
    def test_stop_go_uses_distance_and_each_actual_camera_exposure(self):
        raw=sequence(); result=select_middle(stopped_then_moving(),raw,OFFSETS,100)
        self.assertEqual(result['target_time_seconds'],21.)
        self.assertEqual(result['target_arclength_m'],30.)
        self.assertFalse(result['stationary_time_fallback'])
        self.assertGreater(len({v['tick'] for v in result['selected'].values()}),1)
        for role,selected in result['selected'].items():
            row=raw['cameras'][role]['samples'][selected['tick']]
            self.assertEqual(selected['actual_time_seconds'],row['source_pts_seconds']-100)
            self.assertEqual(selected['source_frame_index'],row['source_frame_index'])
            self.assertLessEqual(abs(selected['target_error_seconds']),.0626)
            self.assertEqual(plans(result,192)[role]['context_ticks'][::2],[0,192])

    def test_stationary_falls_back_to_time_midpoint(self):
        actor={'samples':[{'t':0.,'position':[3,4,0]},{'t':24.,'position':[3,4,0]}]}
        result=select_middle(actor,sequence(),OFFSETS,100)
        self.assertTrue(result['stationary_time_fallback'])
        self.assertEqual(result['target_time_seconds'],12.)
        self.assertEqual(result['route_length_m'],0.)

    def test_holdout_ticks_and_duplicate_source_exposure_are_never_selected(self):
        actor={'samples':[{'t':0.,'position':[0,0,0]},{'t':12.,'position':[0,0,0]},{'t':24.,'position':[12,0,0]}]}
        raw=sequence((0,)*6)
        raw['cameras']['back']['samples'][143]['source_frame_index']=raw['cameras']['back']['samples'][144]['source_frame_index']
        result=select_middle(actor,raw,OFFSETS,100,reserved_ticks=(48,144))
        self.assertEqual(result['target_time_seconds'],18.)
        self.assertEqual(result['selected']['front']['tick'],143)
        self.assertEqual(result['selected']['back']['tick'],145)
        for role,row in result['selected'].items():
            self.assertNotIn(row['tick'],(48,144))
            self.assertNotIn(row['source_frame_index'],{raw['cameras'][role]['samples'][t]['source_frame_index'] for t in (48,144)})

    def test_near_end_target_uses_a_distinct_interior_frame_or_fails(self):
        actor={'samples':[{'t':0.,'position':[0,0,0]},{'t':23.9,'position':[0,0,0]},{'t':24.,'position':[10,0,0]}]}
        raw=sequence((0,)*6);result=select_middle(actor,raw,OFFSETS,100)
        self.assertAlmostEqual(result['target_time_seconds'],23.95)
        self.assertEqual(result['selected']['front']['actual_time_seconds'],23.625)
        with self.assertRaisesRegex(ValueError,'no distinct'):
            select_middle(actor,raw,OFFSETS,100,reserved_ticks=range(1,192))

    def test_explicit_bank_bypasses_only_temporal_guard_and_keeps_pose_identity(self):
        manifest,clean,vehicle=spatial_bank();original=copy.deepcopy(manifest)
        with self.assertRaises(AtlasError):context_indices(manifest['views'])
        indices=manifest_context_indices(manifest)
        self.assertEqual(indices,[0,1,6,7,8,9,10,11,12,13])
        contexts,targets,policy=local_camera_bank(manifest,clean,vehicle)
        self.assertEqual(policy['context_indices'],[6,7,8,9,10,11])
        self.assertEqual(len(targets),18)
        self.assertEqual(manifest,original)
        for i,context,witness in zip(indices[2:8],contexts,policy['context_source_witnesses']):
            self.assertEqual(witness['c2w'],manifest['views'][i]['c2w'])
            self.assertEqual(witness['time_seconds'],manifest['views'][i]['time_seconds'])
        for key,change in [('time_seconds',lambda v:v.update(time_seconds=12.)),
                           ('pose',lambda v:v['c2w'][0].__setitem__(3,999.)),
                           ('image',lambda v:v.update(image_sha256='different'))]:
            changed=copy.deepcopy(manifest);change(changed['views'][6])
            with self.subTest(key=key),self.assertRaisesRegex(AtlasError,'changed'):
                manifest_context_indices(changed)

    def test_masked_side_endpoints_are_optional_but_selected_middle_is_not(self):
        manifest,_,_=spatial_bank()
        manifest['views']=[v for v in manifest['views'] if not(v['camera']=='right_repeater' and v['anchor_role']!='middle')]
        self.assertEqual(len(manifest_context_indices(manifest)),10)
        manifest['views']=[v for v in manifest['views'] if not(v['camera']=='right_repeater' and v['anchor_role']=='middle')]
        with self.assertRaisesRegex(AtlasError,'all six'):
            manifest_context_indices(manifest)

    def test_r9_configuration_does_not_enable_spatial_preparation(self):
        old=configuration(); spatial=configuration({'street_recipe':COMPOSITE_STREET_RECIPE,'anchor_reserved_ticks':[48,144]})
        self.assertNotIn('street_recipe',old)
        self.assertEqual({k:v for k,v in spatial.items() if k not in ('street_recipe','anchor_reserved_ticks')},old)
        self.assertEqual(spatial['anchor_reserved_ticks'],[48,144])


if __name__=='__main__':unittest.main()
