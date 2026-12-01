import copy
import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from rig_pipeline.providers.blend import handover_policy, route_polyline, local_weights, blend_worlds, read_ply
from rig_pipeline.providers.spz import write_ply


def trajectory(points):
    return {'samples': [dict(t=float(i), position=list(p), yaw=0.) for i, p in enumerate(points)]}


def policy(anchor, actor):
    return handover_policy({'anchor_arclength_m': anchor,
                             'support_interval_arclength_m': [0., 100.],
                             'body_ground_position': [anchor, 0., 0.],
                             'route_length_m': route_polyline(actor, dimensions=3)[2]})


class OneSidedBlendTests(unittest.TestCase):
    def test_linear_handover_has_no_lateral_or_forward_cutoff(self):
        actor = trajectory([[0., 0., 0.], [100., 0., 0.]])
        points = np.array([[-200, 0, 0], [48, 0, 0], [51, 0, 0], [54, 0, 0],
                           [250, 600, 300]], float)
        np.testing.assert_allclose(local_weights(points, actor, policy(60, actor)), [0, 0, .5, 1, 1])
        # An anchor at the first exposure still has a real handover behind it;
        # clipping arc length to the observed endpoints would lose that boundary.
        np.testing.assert_allclose(local_weights(np.array([[-12, 0, 0], [-9, 0, 0],
                                                           [-6, 0, 0], [110, 0, 0]]),
                                                actor, policy(0, actor)), [0, .5, 1, 1])

    def test_curved_route_and_arbitrary_shared_rigid_transform(self):
        actor = trajectory([[0., 0., 0.], [20., 0., 0.], [20., 30., 0.]])
        p = policy(30., actor)
        points = np.array([[0, 0, 0], [19, 0, 0], [20, 1, 0], [20, 5, 0], [20, 100, 0]], float)
        expected = local_weights(points, actor, p)
        np.testing.assert_allclose(expected, [0, 1 / 6, .5, 1, 1])
        rotation = Rotation.from_euler('xyz', [.6, -.8, 1.2]).as_matrix()
        shift = np.array([70., -30., 15.])
        moved = copy.deepcopy(actor)
        for sample in moved['samples']:
            sample['position'] = (rotation @ sample['position'] + shift).tolist()
        actual = local_weights(points @ rotation.T + shift, moved, policy(30., moved))
        np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=0)

    def test_short_and_stationary_routes_use_full_local_field(self):
        for length in (0., 10., 23.99):
            actor = trajectory([[0., 0., 0.], [length, 0., 0.]])
            p = policy(length / 2, actor)
            self.assertTrue(p['full_local_field'])
            np.testing.assert_array_equal(local_weights(np.array([[-1000., 900., 70.],
                                                                   [1000., 0., -80.]]), actor, p), [1, 1])
        actor = trajectory([[0., 0., 0.], [24., 0., 0.]])
        self.assertFalse(policy(12., actor)['full_local_field'])

    def test_alpha_partition_and_nonopacity_properties_survive_export(self):
        actor = trajectory([[0., 0., 0.], [100., 0., 0.]])
        xyz = np.array([[48., 0, 0], [51., 0, 0], [54., 0, 0], [200., 100, 30]])
        cloud = {'xyz': xyz, 'alpha': np.full(4, .8), 'color_sh0': np.zeros((4, 3)),
                 'scales_log': np.tile(np.log([.1, .2, .3]), (4, 1)),
                 'quaternion_xyzw': Rotation.from_euler('z', [.1, .2, .3, .4]).as_quat()}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, color in [('route', .1), ('local', .2)]:
                write_ply(dict(cloud, color_sh0=np.full((4, 3), color)), root / (name + '.ply'))
            result = blend_worlds(root / 'route.ply', root / 'local.ply', actor, policy(60., actor), root / 'combined')
            out, names = read_ply(result['ply_path'])
            opacity = names.index('opacity')
            untouched = [i for i in range(len(names)) if i != opacity]
            sources = [read_ply(root / (name + '.ply'))[0] for name in ('route', 'local')]
            for point in xyz:
                rows = out[np.all(out[:, :3] == point, axis=1)]
                alpha_sum = np.sum(1 / (1 + np.exp(-rows[:, opacity].astype(float))))
                self.assertAlmostEqual(alpha_sum, .8, places=6)
                for row in rows:
                    self.assertTrue(any(np.array_equal(row[untouched], source[untouched])
                                        for rows_source in sources for source in rows_source))


if __name__ == '__main__':
    unittest.main()
