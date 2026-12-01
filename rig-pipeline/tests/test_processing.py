"""Focused tests for input rejection, masks and resumable stage integrity."""
import json
from pathlib import Path
import tempfile
import time
import unittest
import importlib.util
import subprocess
import sys
import os
import threading
import struct

from rig_pipeline.processing import CAMERAS, configuration, prepare, _run_isolated
from rig_pipeline.processing.worker import cached, receipt

HAS_NUMERICAL = all(importlib.util.find_spec(name) for name in ["numpy", "cv2"])
if HAS_NUMERICAL:
    import numpy as np
    from rig_pipeline.processing.masking import static_keep_mask, atlas_known_fraction


class ProcessingTests(unittest.TestCase):
    def test_virtualenv_executable_symlink_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            executable = Path(d) / "venv/bin/python"
            executable.parent.mkdir(parents=True)
            executable.symlink_to("/usr/bin/python3")
            self.assertEqual(configuration({"python": executable})["python"], str(executable))

    def test_camera_duplicates_and_incomplete_roles_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            job = Path(d)
            with self.assertRaisesRegex(ValueError, "Exactly"):
                prepare(job, {}, {}, lambda *_: None)
            paths = {}
            for camera in CAMERAS:
                paths[camera] = job / (camera + ".mp4")
                paths[camera].write_bytes(b"same uploaded video")
            with self.assertRaisesRegex(ValueError, "different video bytes"):
                prepare(job, paths, {}, lambda *_: None)

    @unittest.skipUnless(HAS_NUMERICAL, "Run the geometry interpreter to check numerical masks")
    def test_mask_keeps_valid_background_and_removes_actor_shadow(self):
        h, w = 100, 200
        valid = np.ones((h, w), bool); valid[:, :4] = False
        vehicle = np.zeros((h, w), float); vehicle[30:45, 80:100] = 1
        irrelevant = np.zeros((h, w), float); irrelevant[50:60, 160:170] = 1
        pred = {"labels": [3, 10], "scores": [.9, .9], "boxes": [[80, 30, 100, 45], [160, 50, 170, 60]],
                "masks": np.array([vehicle[None], irrelevant[None]])}
        ego = np.zeros((h, w), bool); ego[90:, 30:40] = True
        keep, detail = static_keep_mask(valid, ego, pred)
        self.assertFalse(keep[35, 90]); self.assertFalse(keep[55, 90])
        self.assertFalse(keep[95, 35]); self.assertFalse(keep[20, 0])
        self.assertTrue(keep[55, 165]); self.assertTrue(keep[10, 150])
        self.assertEqual(len(detail["detections"]), 1)

    @unittest.skipUnless(HAS_NUMERICAL, "Run the geometry interpreter to check numerical masks")
    def test_static_support_outside_atlas_crop_is_not_conditioning_evidence(self):
        keep = np.zeros((416, 640), bool)
        keep[:20] = True
        self.assertGreater(float(keep.mean()), .005)
        self.assertEqual(atlas_known_fraction(keep), 0)
        keep[28:388] = True
        self.assertEqual(atlas_known_fraction(keep), 1)

    def test_completed_stage_cannot_reuse_changed_output(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "output.json"; p.write_text("{}")
            record = Path(d) / "stage.json"
            receipt(record, "recipe", [p], time.monotonic())
            self.assertTrue(cached(record, "recipe"))
            p.write_text('{"changed":true}')
            with self.assertRaisesRegex(ValueError, "output changed"):
                cached(record, "recipe")

    @unittest.skipUnless(os.name == "posix", "Process-group cleanup requires POSIX")
    def test_timeout_kills_owned_grandchild_that_ignores_sigterm(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "child.pid"
            child = "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)"
            parent = ("import subprocess,sys,time,signal;from pathlib import Path;"
                      "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
                      "p=subprocess.Popen([sys.executable,'-c',sys.argv[2]]);"
                      "Path(sys.argv[1]).write_text(str(p.pid));time.sleep(60)")
            with open(os.devnull, "w") as log:
                with self.assertRaises(subprocess.TimeoutExpired):
                    _run_isolated([sys.executable, "-c", parent, str(pidfile), child], None, log, timeout=.4, grace_seconds=.2)
            pid = int(pidfile.read_text())
            for _ in range(20):
                result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
                if result.returncode or result.stdout.strip().startswith("Z"):
                    break
                time.sleep(.05)
            self.assertTrue(result.returncode or result.stdout.strip().startswith("Z"), "Owned grandchild survived cancellation")

    @unittest.skipUnless(os.name == "posix", "Process-group cleanup requires POSIX")
    def test_failed_worker_kills_owned_grandchild_and_preserves_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "child.pid"
            child = ("import signal,time,os,sys;from pathlib import Path;"
                     "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
                     "Path(sys.argv[1]).write_text(str(os.getpid()));time.sleep(60)")
            parent = ("import subprocess,sys,time;from pathlib import Path;"
                      "subprocess.Popen([sys.executable,'-c',sys.argv[2],sys.argv[1]]);"
                      "\nwhile not Path(sys.argv[1]).exists(): time.sleep(.01)"
                      "\nraise SystemExit(7)")
            with open(os.devnull, "w") as log:
                result = _run_isolated([sys.executable, "-c", parent, str(pidfile), child], None, log, timeout=5, grace_seconds=.2)
            self.assertEqual(result.returncode, 7)
            pid = int(pidfile.read_text())
            for _ in range(20):
                state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
                if state.returncode or state.stdout.strip().startswith("Z"):
                    break
                time.sleep(.05)
            self.assertTrue(state.returncode or state.stdout.strip().startswith("Z"), "Owned grandchild survived worker failure")

    @unittest.skipUnless(os.name == "posix", "Process-group cleanup requires POSIX")
    def test_parallel_stage_cancellation_event_stops_worker(self):
        event=threading.Event();timer=threading.Timer(.1,event.set);timer.start()
        try:
            with open(os.devnull,'w') as log, self.assertRaises(InterruptedError):
                _run_isolated([sys.executable,'-c','import time;time.sleep(30)'],None,log,timeout=10,grace_seconds=.1,cancel_event=event)
        finally:timer.cancel()

    @unittest.skipUnless(HAS_NUMERICAL, "Run geometry interpreter for traffic fitting")
    def test_traffic_uses_actual_exposure_times_and_measured_heading(self):
        from rig_pipeline.processing.traffic import projected_box,fit_track
        pose=np.eye(4);pose[:3,:3]=np.array([[0,0,1],[-1,0,0],[0,-1,0]]);pose[:3,3]=[-10,0,2]
        K=np.array([[500,0,320],[0,500,208],[0,0,1.]])
        times=np.arange(7)*.5+.1933;items=[]
        for t in times:
            center=np.array([15+2*t,3,0.]);box=projected_box(center,0,[4.6,1.82,1.48],K,pose)
            items.append({'time':float(t),'contact':center.tolist(),'c2w':pose.tolist(),'K':K.tolist(),'bbox':box.tolist(),'class_name':'car'})
        fit,reason=fit_track(items,0.)
        self.assertIsNone(reason);self.assertIsNotNone(fit)
        self.assertEqual([s['t'] for s in fit['samples']],times.tolist())
        self.assertAlmostEqual(fit['speed_mps'],2,delta=.15)
        self.assertLess(max(abs(s['yaw']) for s in fit['samples']),.05)
        self.assertGreater(fit['median_box_iou'],.95)
        self.assertEqual(fit['samples'][0]['t'],.1933)
        self.assertEqual(fit['samples'][-1]['t'],3.1933)

    @unittest.skipUnless(HAS_NUMERICAL, "Run geometry interpreter for traffic fitting")
    def test_traffic_rejects_unmeasured_gaps_and_stationary_heading(self):
        from rig_pipeline.processing.traffic import fit_track
        items=[{'time':float(t),'contact':[10.,2.,0.]} for t in [0,.5,1,1.5,2]]
        fit,reason=fit_track(items,0);self.assertIsNone(fit);self.assertIn('heading',reason)
        items[-1]['time']=3
        fit,reason=fit_track(items,0);self.assertIsNone(fit);self.assertIn('gap',reason)

    @unittest.skipUnless(HAS_NUMERICAL, 'Run geometry interpreter for material values')
    def test_photographic_color_decodes_srgb_transfer(self):
        from rig_pipeline.processing.appearance import srgb8_to_linear
        values=srgb8_to_linear([0,128,255])
        np.testing.assert_allclose(values,[0,.21586050011389926,1],rtol=1e-12)
        with self.assertRaises(ValueError):srgb8_to_linear([256,0,0])
        with self.assertRaises(ValueError):srgb8_to_linear([float('nan'),0,0])

    @unittest.skipUnless(HAS_NUMERICAL, 'Run geometry interpreter for body sampling')
    def test_lamp_exclusion_preserves_real_red_body_color(self):
        from rig_pipeline.processing.appearance import body_paint_pixels
        rgb=np.full((100,100,3),70,np.uint8);mask=np.zeros((100,100),np.uint8);mask[10:90,10:90]=1
        rgb[42:60,10:90]=[250,8,4]
        measured=body_paint_pixels(rgb,mask,[10,10,90,90])
        np.testing.assert_array_equal(np.median(measured,axis=0),[70,70,70])
        rgb[:]=[180,30,20]
        np.testing.assert_array_equal(np.median(body_paint_pixels(rgb,mask,[10,10,90,90]),axis=0),[180,30,20])
        self.assertEqual(len(body_paint_pixels(rgb,np.zeros_like(mask),[10,10,90,90])),0)

    @unittest.skipUnless(HAS_NUMERICAL, 'Run geometry interpreter for GLB material correction')
    def test_material_patch_preserves_binary_nodes_and_float_precision(self):
        from rig_pipeline.processing.appearance import apply_vehicle_materials,srgb8_to_linear
        document={'asset':{'version':'2.0'},'nodes':[{'name':'fixed-transform','translation':[1,2,3]}],
                  'materials':[{'name':'paint','pbrMetallicRoughness':{'baseColorFactor':[.5,.5,.5,1]}}]}
        encoded=json.dumps(document).encode();encoded+=b' '*(-len(encoded)%4)
        binary=struct.pack('<II',4,0x004e4942)+b'\x00\x01\x02\x03'
        source=struct.pack('<IIIII',0x46546c67,2,20+len(encoded)+len(binary),len(encoded),0x4e4f534a)+encoded+binary
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'mesh.glb';path.write_bytes(source);apply_vehicle_materials(path,[109,56,45]);result=path.read_bytes()
            n=struct.unpack_from('<I',result,12)[0];updated=json.loads(result[20:20+n])
            self.assertEqual(result[20+n:],binary);self.assertEqual(updated['nodes'],document['nodes'])
            self.assertEqual(updated['materials'][0]['pbrMetallicRoughness']['baseColorFactor'],srgb8_to_linear([109,56,45])+[1.])
            self.assertNotEqual(updated['materials'][0]['pbrMetallicRoughness']['baseColorFactor'][0],round(srgb8_to_linear([109,56,45])[0]*255)/255)

    @unittest.skipUnless(HAS_NUMERICAL, 'Run geometry interpreter for lamp materials')
    def test_lamp_lenses_keep_glass_and_reflectors_unchanged(self):
        from rig_pipeline.processing.appearance import apply_vehicle_materials
        materials=[{'name':name,'pbrMetallicRoughness':{'baseColorFactor':[.025,.045,.055,1]}} for name in ['lens_red','lens','glass','reflector']]
        document={'asset':{'version':'2.0'},'materials':materials};encoded=json.dumps(document).encode();encoded+=b' '*(-len(encoded)%4)
        source=struct.pack('<IIIII',0x46546c67,2,20+len(encoded),len(encoded),0x4e4f534a)+encoded
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'mesh.glb';path.write_bytes(source);apply_vehicle_materials(path,[100,100,100]);result=path.read_bytes();n=struct.unpack_from('<I',result,12)[0];updated=json.loads(result[20:20+n])['materials']
            self.assertGreater(updated[0]['emissiveFactor'][0],100*updated[0]['emissiveFactor'][1])
            self.assertTrue(all(x>0 for x in updated[1]['emissiveFactor']))
            self.assertEqual(updated[2:],materials[2:])


if __name__ == "__main__":
    unittest.main()
