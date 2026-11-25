import { test } from 'node:test';
import assert from 'node:assert/strict';
import { poseAt } from '../app/replay-sampling.js';

const track = {
  samples: [
    { t: 0.25, position: [0, 0, 0] },
    { t: 0.375, position: [2, 0, 1] },
    { t: 2, position: [9, 9, 9] },
  ],
};
test('vehicle motion is bounded by observations and does not bridge an occlusion', () => {
  assert.deepEqual(poseAt(track, 0.3125, 0.5), { position: [1, 0, 0.5], yaw: 0 });
  for (const time of [1, 0.249, 2.001]) assert.equal(poseAt(track, time, 0.5), null);
  assert.deepEqual(poseAt(track, 2, 0.5), { position: [9, 9, 9], yaw: 0 });
});
test('measured headings interpolate across the shortest arc', () => {
  const turning = {
    samples: [
      { t: 0, position: [0, 0, 0], yaw: 3.1 },
      { t: 0.5, position: [1, 2, 3], yaw: -3.1 },
    ],
  };
  assert.ok(Math.abs(poseAt(turning, 0.25, 0.5).yaw - Math.PI) < 1e-8);
});
