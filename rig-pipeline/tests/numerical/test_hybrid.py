import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import numpy as np
from scipy.spatial.transform import Rotation

from rig_pipeline.providers.atlas import WORLD_PROMPT
from rig_pipeline.providers.client import AtlasClient, AtlasError, read, save
from rig_pipeline.providers.geometry import CAMERAS, camera, pose_at_heading, ATLAS_FROM_RIG
from rig_pipeline.providers.local import local_camera_bank
from rig_pipeline.providers.blend import local_weights, blend_worlds, read_ply
from rig_pipeline.providers.hybrid import build_combined
from rig_pipeline.providers.spz import write_ply


def actor():
    return {"samples": [{"t": t, "position": [10 * t, 0, -1.0], "yaw": 0.0} for t in [0.0, 1.0, 2.0]]}


def fixture():
    K = [[700, 0, 640], [0, 700, 360], [0, 0, 1]]
    views = []
    clean = []
    for t in [0.0, 1.0, 2.0]:
        for index, role in enumerate(CAMERAS):
            pose = pose_at_heading([10 * t + (index - 2.5) * 0.2, (index % 2 - 0.5) * 1.2, 0], index * np.pi / 3)
            views.append({"id": f"{t}-{role}", "camera": role, "time_seconds": t, "c2w": pose.tolist()})
            clean.append({"camera": camera(K, pose), "imageAsset": {"assetId": f"asset_{len(clean)}"}})
    return {"views": views}, clean, actor()


def ply(path, color=0.0):
    xyz = np.array([[x, 0, -1] for x in [0, 6, 10, 14, 20]], float)
    n = len(xyz)
    cloud = {
        "xyz": xyz,
        "alpha": np.full(n, 0.8),
        "color_sh0": np.full((n, 3), color),
        "scales_log": np.log(np.tile([0.1, 0.2, 0.3], (n, 1))),
        "quaternion_xyzw": Rotation.from_euler("z", np.linspace(0, 0.5, n)).as_quat(),
    }
    write_ply(cloud, path)


class LocalGeometryTests(unittest.TestCase):
    def test_local_context_centroid_and_targets_restore_once(self):
        manifest, clean, vehicle = fixture()
        contexts, targets, policy = local_camera_bank(manifest, clean, vehicle)
        self.assertEqual(len(contexts), 6)
        self.assertEqual(len(targets), 18)
        np.testing.assert_allclose(
            np.mean([c["camera"]["extrinsics"]["position"] for c in contexts], axis=0), 0, atol=1e-12
        )
        centroid = np.asarray(policy["local_centroid_rig"])
        for target, original in zip(targets, policy["target_rig_c2w"]):
            restored = ATLAS_FROM_RIG.T @ np.array(target["camera"]["extrinsics"]["position"]) + centroid
            np.testing.assert_allclose(restored, np.array(original)[:3, 3], atol=1e-12)
        self.assertEqual(policy["translation_application_count"], 1)

    def test_local_bank_is_equivariant_to_world_translation_and_yaw(self):
        manifest, clean, vehicle = fixture()
        c, t, p = local_camera_bank(manifest, clean, vehicle)
        rotation = Rotation.from_euler("z", 0.8).as_matrix()
        shift = np.array([100.0, -40, 2.0])
        moved = copy.deepcopy(manifest)
        other = []
        for v in moved["views"]:
            pose = np.array(v["c2w"])
            pose[:3, :3] = rotation @ pose[:3, :3]
            pose[:3, 3] = rotation @ pose[:3, 3] + shift
            v["c2w"] = pose.tolist()
            other.append(
                {"camera": camera([[700, 0, 640], [0, 700, 360], [0, 0, 1]], pose), "imageAsset": {"assetId": "image"}}
            )
        a = {
            "samples": [
                dict(s, position=(rotation @ np.array(s["position"]) + shift).tolist(), yaw=s["yaw"] + 0.8)
                for s in vehicle["samples"]
            ]
        }
        _, _, q = local_camera_bank(moved, other, a)
        for x, y in zip(p["target_rig_c2w"], q["target_rig_c2w"]):
            x, y = np.array(x), np.array(y)
            np.testing.assert_allclose(y[:3, 3], rotation @ x[:3, 3] + shift, atol=1e-12)
            np.testing.assert_allclose(y[:3, :3], rotation @ x[:3, :3], atol=1e-12)


class UploadTests(unittest.TestCase):
    def test_parallel_uploads_have_single_writer_dedup_and_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = []
            for index in range(5):
                path = root / f"{index}.png"
                path.write_bytes(bytes([index]))
                paths.append(path)
            client = object.__new__(AtlasClient)
            client.directory = root
            client.cancel_event = None
            lock = threading.Lock()
            active = 0
            maximum = 0
            calls = []
            failed = [False]

            def cli(label, args, timeout=90):
                nonlocal active, maximum
                path = Path(args[2])
                with lock:
                    active += 1
                    maximum = max(maximum, active)
                    calls.append(path.name)
                time.sleep(0.01)
                with lock:
                    active -= 1
                if path.name == "2.png" and not failed[0]:
                    failed[0] = True
                    raise AtlasError("controlled failure")
                return {"id": "asset_" + path.stem}

            client.cli = cli
            writer_threads = []
            from rig_pipeline.providers import client as module

            real_save = module.save

            def capture_save(path, value):
                writer_threads.append(threading.get_ident())
                real_save(path, value)

            with patch.object(module, "save", capture_save):
                with self.assertRaises(AtlasError):
                    client.upload_many(paths + [paths[0]])
                self.assertEqual(len(read(root / "uploads.json")), 4)
                values = client.upload_many(paths + [paths[0]])
            self.assertEqual(values[0], values[-1])
            self.assertEqual(calls.count("2.png"), 2)
            self.assertTrue(1 < maximum <= 4)
            self.assertEqual(set(writer_threads), {threading.get_ident()})
            self.assertEqual(len(read(root / "uploads.json")), 5)


class OrchestrationTests(unittest.TestCase):
    def test_failed_branch_cancels_and_joins_other_owned_poll_thread(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            prepared = root / "prepared.json"
            prepared.write_text("{}")
            stopped = threading.Event()

            class Client:
                def __init__(self, directory, progress):
                    self.directory = directory
                    self.progress = progress

            def route(job_dir, manifest, **kwargs):
                kwargs["_after_cleanup"]({}, [], actor())
                if kwargs["_cancel_event"].wait(3):
                    stopped.set()
                    raise AtlasError("stopped")
                raise AssertionError("Owned route poller was not cancelled")

            start = time.monotonic()
            with (
                patch("rig_pipeline.providers.atlas._input_identity", return_value=({}, {})),
                patch("rig_pipeline.providers.atlas.build_world", side_effect=route),
                patch("rig_pipeline.providers.hybrid.AtlasClient", Client),
                patch("rig_pipeline.providers.hybrid.generate_local", side_effect=RuntimeError("controlled failure")),
            ):
                with self.assertRaisesRegex(RuntimeError, "controlled failure"):
                    build_combined(root, prepared, quality="hybrid", progress=lambda *args: None, _preserve_route=True)
            self.assertTrue(stopped.is_set())
            self.assertLess(time.monotonic() - start, 2)

    def test_preview_runs_on_caller_while_refinement_inflight_and_result_resumes(self):
        self.exercise_progressive_recipe()

    def test_exposure_handover_corrects_both_fields_without_additional_anchor(self):
        # start_bank is stubbed as eligible below. This mode must never request
        # it, while preserving both exposure passes and immutable resumption.
        self.exercise_progressive_recipe("chisel-exposure-handover-v4")

    def exercise_progressive_recipe(self, recipe="chisel-exposure-handover-v4"):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            prepared = root / "prepared.json"
            prepared.write_text("{}")
            seen = threading.Event()
            refining = threading.Event()
            caller = threading.get_ident()
            vehicle = actor()
            policy = {
                "anchor_arclength_m": 10,
                "support_interval_arclength_m": [5, 15],
                "body_ground_position": [10, 0, -1],
                "local_centroid_rig": [10, 0, 0],
                "route_length_m": 20.0,
            }

            class Client:
                def __init__(self, directory, progress):
                    self.directory = directory
                    self.directory.mkdir(parents=True, exist_ok=True)
                    self.progress = progress

            def route(job_dir, manifest, **kwargs):
                job_dir.mkdir()
                path = job_dir / "street.ply"
                ply(path, 0.1)
                receipt = job_dir / "receipt.json"
                save(receipt, {})
                kwargs["_after_cleanup"]({}, [], vehicle)
                return {"ply_path": path, "receipt": receipt, "warnings": []}

            def generate(client, manifest, cleaned, vehicle, prompt):
                save(client.directory / "local-camera-policy.json", policy)
                return [], client.directory, policy

            def local(client, frames, directory, policy, prompt, refined=False):
                if refined:
                    refining.set()
                    self.assertTrue(seen.wait(3))
                name = "local-refined" if refined else "local-draft"
                p = client.directory.parent / name
                p.mkdir()
                ply(p / "street.ply", 0.3 if refined else 0.2)
                save(p / "receipt.json", {})
                return {"id": name, "name": name, "ply_path": p / "street.ply", "receipt": p / "receipt.json"}

            def preview(world):
                self.assertEqual(threading.get_ident(), caller)
                self.assertTrue(refining.wait(3))
                self.assertTrue(world["is_preview"])
                seen.set()

            bank = ([], [], policy)
            prepared_input = {}
            if recipe == "chisel-exposure-handover-v4":
                # This fixture exercises accepted v2 execution/resume. New v3
                # route omission has separate tests with complete camera banks.
                save(
                    root / "provider-private/combined-input-identity.json",
                    {"version": 2, "quality": "hybrid", "prepared": {}, "street_recipe": recipe},
                )
            with (
                patch("rig_pipeline.providers.atlas._input_identity", return_value=(prepared_input, {})),
                patch("rig_pipeline.providers.atlas.build_world", side_effect=route) as build,
                patch("rig_pipeline.providers.hybrid.AtlasClient", Client),
                patch("rig_pipeline.providers.hybrid.generate_local", side_effect=generate) as chisel,
                patch("rig_pipeline.providers.hybrid.build_local_splats", side_effect=local),
                patch("rig_pipeline.providers.local.local_camera_bank", return_value=bank),
                patch(
                    "rig_pipeline.providers.appearance.match_source_exposure", side_effect=lambda result, *_: result
                ) as exposure,
            ):
                result = build_combined(
                    root,
                    prepared,
                    quality="hybrid",
                    progress=lambda *args: None,
                    on_preview=preview,
                    street_recipe=recipe,
                )
                self.assertFalse(result["is_preview"])
                self.assertEqual(len(result["variants"]), 5)
                restored = build_combined(
                    root,
                    prepared,
                    quality="hybrid",
                    progress=lambda *args: None,
                    on_preview=lambda _: self.fail("preview repeated"),
                    street_recipe=recipe,
                )
                self.assertEqual(restored, result)
                self.assertEqual(build.call_count, 1)
                self.assertEqual(chisel.call_count, 1)
                self.assertEqual(exposure.call_count, 2)
                if recipe == "chisel-exposure-handover-v4":
                    self.assertEqual(
                        {call.args[-1].name for call in exposure.call_args_list}, {"middle_draft", "middle_refined"}
                    )
                if recipe:
                    self.assertEqual(read(root / "provider-private/blend-policy.json")["blend_policy_version"], 3)
                    with self.assertRaisesRegex(AtlasError, "inputs or quality changed"):
                        build_combined(root, prepared, quality="fast", progress=lambda *args: None)


if __name__ == "__main__":
    unittest.main()
