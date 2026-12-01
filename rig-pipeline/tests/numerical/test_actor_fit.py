import unittest,math
import numpy as np
from rig_pipeline.processing.actor_fit import ground_witness,split_gaps,choose_motion,Hull,prep_observation,mask_for,motion_onset


class FallbackIntegrationTests(unittest.TestCase):
 def test_batched_full_mesh_matches_triangle_reference_including_near_clip(self):
  import cv2,trimesh
  from rig_pipeline.processing.actor_fit import silhouette,clipped_triangle
  mesh=trimesh.creation.box(extents=[1.,.8,1.2]);K=np.array([[200,0,320],[0,200,208],[0,0,1]])
  obs={'K':K.tolist(),'c2w':np.eye(4).tolist()}
  for depth in [.12,2.]:
   with self.subTest(depth=depth):
    sample={'position':[0,0,depth],'yaw':0};camera=mesh.vertices+sample['position'];expected=np.zeros((416,640),np.uint8)
    for face in mesh.faces:
     points=clipped_triangle(camera[face])
     if len(points)<3:continue
     uv=points[:,:2]/points[:,2:]*[200,200]+[320,208]
     cv2.fillConvexPoly(expected,np.clip(np.rint(uv),-100000,100000).astype(np.int32),1)
    np.testing.assert_array_equal(silhouette(mesh.vertices,mesh.faces,sample,obs),expected.astype(bool))
 def fixture(self):
  views=[];inventory=[]
  for i in range(9):
   view={'id':f'front-{i}', 'camera':'front','time':i*.5,'K':np.eye(3).tolist(),'c2w':np.eye(4).tolist(),'image':'unused-test-image'}
   views.append(view);inventory.append({'view':view['id'],'detections':[{'track_id':'front-0001','class_name':'car','confidence':.99,'bbox':[0,100,60,200],'polygon':[[0,100],[60,100],[60,200],[0,200]]}]})
  return inventory,views
 def test_preserves_accepted_identity_and_requires_clipped_support(self):
  from rig_pipeline.processing.actor_fit import candidate_groups
  inventory,views=self.fixture()
  self.assertEqual(len(candidate_groups(inventory,views)),1)
  self.assertEqual(candidate_groups(inventory,views,{'front-0001'}),[])
  for row in inventory:row['detections'][0]['bbox']=[100,100,160,200]
  self.assertEqual(candidate_groups(inventory,views),[])
 def test_missing_exposures_split_candidates(self):
  from rig_pipeline.processing.actor_fit import candidate_groups
  inventory,views=self.fixture();views[5]['time']=6
  self.assertEqual(candidate_groups(inventory,views),[])
 def test_duplicate_suppression_needs_simultaneous_support(self):
  from rig_pipeline.processing.actor_fit import overlaps_existing
  samples=[{'t':i*.5,'position':[i,0,0]}for i in range(4)]
  self.assertTrue(overlaps_existing(samples,[{'samples':samples}]))
  shifted=[{**s,'t':s['t']+10}for s in samples]
  self.assertFalse(overlaps_existing(samples,[{'samples':shifted}]))
 def test_invalid_budget_is_rejected_before_work(self):
  from rig_pipeline.processing.actor_fit import restore_clipped_tracks
  for budget in [float('nan'),float('inf'),0,121]:
   with self.subTest(budget=budget),self.assertRaises(ValueError):
    restore_clipped_tracks([],[],0,'.','.',[],max_seconds=budget)
 def test_full_mesh_failure_never_publishes_candidate_or_changes_existing(self):
  import copy,tempfile
  from pathlib import Path
  from unittest.mock import patch
  from types import SimpleNamespace
  from rig_pipeline.processing import actor_fit as af,traffic
  inventory,views=self.fixture();samples=[{'t':v['time'],'view':v['id'],'position':[10+v['time'],0,0],'yaw':0,'silhouette_iou':.9}for v in views]
  candidate={'status':'candidate','mode':'moving_or_stop_then_move','class_prior':'hatchback','dimensions_m':[4.4,1.8,1.5],'geometry_gate':True,'orientation_resolved_by_motion':True,'motion':{'displacement_m':4},'samples':samples}
  existing=[{'id':'kept','samples':[{'t':v['time'],'position':[100,0,0]}for v in views]}];before=copy.deepcopy(existing)
  def asset(kind,dimensions,color,path,library):Path(path).write_bytes(b'fixture')
  with tempfile.TemporaryDirectory()as directory,patch.object(af,'mesh_prior',return_value=SimpleNamespace(kind='hatchback')),patch.object(af,'fit_track',return_value=candidate),patch.object(af,'smooth_candidate',return_value=candidate),patch.object(traffic,'appearance_color',return_value=[80,80,80]),patch.object(traffic,'mesh_asset',side_effect=asset),patch.object(af,'mesh_arrays',return_value=(None,None)),patch.object(af,'silhouette',return_value=np.zeros((416,640),bool)):
   actors,rejected,_=af.restore_clipped_tracks(inventory,views,0,'.',directory,existing)
   self.assertEqual(actors,[]);self.assertIn('complete mesh',rejected[0]['reason']);self.assertEqual(existing,before);self.assertEqual(list(Path(directory).glob('*.glb')),[])


if __name__=='__main__':unittest.main()

class CandidateSafetyTests(unittest.TestCase):
 def observation(self):
  # Camera2m above ground: RDF right=-Y, down=-Z, front=+X.
  pose=np.array([[0,0,1,0],[-1,0,0,0],[0,-1,0,2],[0,0,0,1]],float)
  return {'polygon':[[0,200],[90,200],[90,350],[0,350]],'K':[[400,0,320],[0,400,208],[0,0,1]],'c2w':pose.tolist()}
 def test_side_clipping_keeps_ground_but_bottom_clipping_does_not(self):
  o=self.observation();self.assertIsNotNone(ground_witness(o,0));o['polygon'][2][1]=415;self.assertIsNone(ground_witness(o,0))
 def test_gap_splits_support_without_extrapolation(self):
  groups=split_gaps([{'time':t}for t in [0,.5,1,3,3.5]]);self.assertEqual([len(g)for g in groups],[3,2])
 def test_motion_does_not_resolve_front_if_reverse(self):
  r=choose_motion([[i*2,0]for i in range(5)],[math.pi]*5,list(range(5)),[.9]*5);self.assertTrue(r['accepted']);self.assertLess(r['heading_motion_alignment'],-.7);self.assertIn('reversal',r['heading_evidence'])
 def test_static_motion_has_no_direction_witness(self):
  r=choose_motion([[0,0]]*5,[0]*5,list(range(5)),[.9]*5);self.assertIsNone(r['heading_motion_alignment'])
 def test_motion_requires_residual_gain_and_boundary_and_persistence(self):
  times=[0,.5,1,1.5,2,2.5];fixed=[.95,.951,.949,.94,.85,.81];moving=[.96]*6
  onset,receipt=motion_onset(fixed,moving,[[0,0],[.1,0],[0,.1],[0,0],[3,0],[4,0]],[[0,0],[.01,0],[0,0],[.01,0],[.5,0],[1,0]],times,3)
  self.assertEqual(onset,4)
  no_onset,_=motion_onset(fixed,moving,[[0,0]]*6,[[0,0],[.01,0],[0,0],[.01,0],[.5,0],[1,0]],times,3);self.assertIsNone(no_onset)
 def test_centroid_residual_model_can_resolve_motion_when_overlap_is_insensitive(self):
  fixed=[.95]*6;moving=[.95]*6;centers=[[0,0],[.1,0],[0,.1],[0,0],[3,0],[4,0]];positions=[[0,0],[.01,0],[0,0],[.01,0],[.5,0],[1,0]]
  onset,_=motion_onset(fixed,moving,centers,positions,[0,.5,1,1.5,2,2.5],3,[[0,0]]*6);self.assertEqual(onset,4)
  unchanged,_=motion_onset(fixed,moving,centers,positions,[0,.5,1,1.5,2,2.5],3,centers);self.assertIsNone(unchanged)
 def test_weak_monocular_range_does_not_veto_projected_motion(self):
  times=[0,.5,1,1.5,2,2.5];centers=[[0,0],[.1,0],[0,.1],[0,0],[3,0],[4,0]]
  onset,receipt=motion_onset([.95]*6,[.95]*6,centers,[[0,0]]*6,times,3,[[0,0]]*6)
  self.assertEqual(onset,4);self.assertTrue(receipt['position_threshold_is_diagnostic_only'])
 def test_near_plane_straddling_hull_is_visible(self):
  from scipy.spatial import ConvexHull
  xyz=np.array([[x,y,z]for x in [-1,1]for y in [-1,1]for z in [-1,1]],float);h=ConvexHull(xyz);edges=np.unique(np.sort(np.concatenate([h.simplices[:,[0,1]],h.simplices[:,[1,2]],h.simplices[:,[2,0]]]),axis=1),axis=0)
  from pathlib import Path
  hull=Hull(xyz,edges,np.ones(3),'test',Path('.'));o=prep_observation({'polygon':[[0,0],[639,0],[639,415],[0,415]],'c2w':np.eye(4).tolist(),'K':[[100,0,320],[0,100,208],[0,0,1]]});self.assertTrue(mask_for(hull,[0,0,0,1,1,1],.5,o).any())
