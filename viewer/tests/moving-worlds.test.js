import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import * as THREE from 'three';
import { Playback, WorldSelection, FollowAnchor, observationTime, worldPresentation, presentationWorldId } from '../app/moving-worlds/state.js';
import { cameraPoseAt, calibratedProjection } from '../app/moving-worlds/cameras.js';
import { poseAt } from '../app/replay-sampling.js';

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => {resolve = yes; reject = no;});
  return {promise, resolve, reject};
};
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-8, `${actual} != ${expected}`);
const matrix = (x, angle = 0) => {
  const m = new THREE.Matrix4().makeRotationZ(angle);
  m.setPosition(x, 2, -.96);
  const a = m.elements;
  return Array.from({length: 4}, (_, row) => Array.from({length: 4}, (_, column) => a[4 * column + row]));
};

const compositeManifest = (refined = false) => ({
  defaultWorld: 'worldlabs', duration: 24, title: 'A drive', cameras: {}, views: [],
  worlds: ['worldlabs', 'r9-route-draft', 'r9-local-draft', 'r9-combined-draft',
    ...(refined ? ['r9-local-refined', 'r9-combined-refined', 'distance-refined', 'composite-draft', 'composite-refined']
      : ['distance-draft', 'composite-draft'])]
    .map(id => ({id, name: `Internal ${id}`, file: `${id}.ply`})),
});

test('composite draft exposes two recipe choices without changing inspection assets', () => {
  const data = compositeManifest(), before = structuredClone(data);
  for (const world of data.worlds) Object.freeze(world);
  Object.freeze(data.worlds); Object.freeze(data);
  assert.deepEqual(worldPresentation(data), {
    choices: [{id: 'r9-combined-draft', name: 'R9 Standard', status: 'Draft preview'},
      {id: 'worldlabs', name: 'R9 Ultra', status: 'Draft preview'}],
    fallback: 'worldlabs',
  });
  assert.deepEqual(data, before);
});

test('final composite prefers refined R9 and maps its main recipe to worldlabs', () => {
  const data = compositeManifest(true), presentation = worldPresentation(data);
  assert.deepEqual(presentation.choices, [
    {id: 'r9-combined-refined', name: 'R9 Standard', status: 'Refined'},
    {id: 'worldlabs', name: 'R9 Ultra', status: 'Refined'},
  ]);
  assert.equal(presentationWorldId(presentation, 'r9-combined-refined'), 'r9-combined-refined');
  for (const hidden of data.worlds.map(world => world.id).filter(id => !presentation.choices.some(world => world.id === id))) {
    assert.equal(presentationWorldId(presentation, hidden), 'worldlabs');
  }
  assert.equal(presentationWorldId(presentation, 'unknown'), 'worldlabs');
});

test('research galleries retain every name and choice without a refinement status', () => {
  const data = {defaultWorld: 'other', worlds: [{id: 'research', name: 'Research control'}, {id: 'other', name: 'Other method'}]};
  const presentation = worldPresentation(data);
  assert.deepEqual(presentation.choices, data.worlds.map(world => ({...world, status: null})));
  assert.equal(presentationWorldId(presentation, data.defaultWorld), 'other');
  assert.equal(presentationWorldId(presentation, 'unknown'), 'research');
  const incomplete = compositeManifest();
  incomplete.worlds = incomplete.worlds.filter(world => world.id !== 'worldlabs');
  assert.equal(worldPresentation(incomplete).choices.length, incomplete.worlds.length);
});

test('ordinary app startup normalizes hidden URLs and keeps the full renderer manifest', async () => {
  const source = (await readFile(new URL('../app/moving-worlds/app.js', import.meta.url), 'utf8')).replace(/^import .*;\n/gm, '');
  for (const refined of [false, true]) {
    const data = compositeManifest(refined), opened = [], nodes = new Map();
    let rendererManifest, finalUrl, complete;
    const finished = new Promise(resolve => {complete = resolve;});
    const node = selector => {
      if (!nodes.has(selector)) nodes.set(selector, {hidden: true, value: '', options: [],
        add(option) {this.options.push(option);}, setAttribute() {}});
      return nodes.get(selector);
    };
    class MovingWorld {
      constructor(_, manifest) {
        rendererManifest = manifest;
        this.mode = 'orbit';
        this.worlds = {current: null, select: async id => {opened.push(id); this.worlds.current = id; return true;}};
      }
      loadActors() {return Promise.resolve();}
      setTime() {}
      draw() {}
    }
    vm.runInNewContext(source, {
      MovingWorld, Playback, worldPresentation, presentationWorldId, URL, URLSearchParams,
      document: {querySelector: node, addEventListener() {}, hidden: false},
      window: {addEventListener() {}}, location: {href: 'http://localhost/?world=r9-route-draft', search: '?world=r9-route-draft'},
      history: {replaceState(_, __, url) {finalUrl = url;}},
      Option: class {constructor(text, value) {this.text = text; this.value = value;}},
      fetch: async () => ({ok: true, json: async () => data}),
      performance: {now: () => 0}, requestAnimationFrame: complete,
      console: {error(error) {throw error;}},
    });
    await finished;
    assert.deepEqual(node('#world').options.map(option => option.text), ['R9 Standard', 'R9 Ultra']);
    assert.equal(node('#world').value, 'worldlabs');
    assert.equal(node('#world-status').textContent, refined ? 'Refined' : 'Draft preview');
    assert.equal(node('#world-status').hidden, false);
    assert.deepEqual(opened, ['worldlabs']);
    assert.equal(finalUrl.searchParams.get('world'), 'worldlabs');
    assert.equal(rendererManifest, data);
    assert.equal(data.worlds.length, refined ? 9 : 6);
  }
});

test('scrubbing pauses; paused clocks and end-of-clip actors do not drift', () => {
  const clock = new Playback(24, 12);
  assert.equal(clock.advance(3), false);
  assert.equal(clock.time, 12);
  clock.toggle();
  clock.advance(.25);
  clock.scrub(8.375);
  clock.advance(9);
  assert.equal(clock.time, 8.375);
  assert.equal(clock.playing, false);
  clock.toggle();
  clock.advance(40);
  assert.equal(clock.time, 24);
  assert.equal(clock.playing, false);
  clock.toggle();
  assert.equal(clock.time, 0);
  assert.equal(clock.playing, true);
});

test('a driving replay loops while playing but scrubbing keeps it paused', () => {
  const clock = new Playback(24, 23.9, true);
  clock.toggle();
  clock.advance(.3);
  near(clock.time, .2);
  assert.equal(clock.playing, true);
  clock.scrub(12);
  assert.equal(clock.advance(30), false);
  assert.equal(clock.time, 12);
});

test('reverse-order field downloads preserve newest choice, playback and camera', async () => {
  const requests = {a: deferred(), b: deferred()};
  const visible = [];
  const clock = new Playback(24, 11.2);
  clock.toggle();
  const camera = {position: [48, -3, 2], quaternion: [0, 0, 0, 1]};
  const original = structuredClone(camera);
  const selection = new WorldSelection(id => requests[id].promise, (_, id) => visible.push(id));
  const a = selection.select('a');
  const b = selection.select('b');
  requests.b.resolve({id: 'b'});
  assert.equal(await b, true);
  requests.a.resolve({id: 'a'});
  assert.equal(await a, false);
  assert.deepEqual(visible, ['b']);
  assert.equal(selection.current, 'b');
  assert.equal(clock.time, 11.2);
  assert.equal(clock.playing, true);
  assert.deepEqual(camera, original);
  assert.equal(await selection.select('a'), true);
  assert.deepEqual(visible, ['b', 'a']);
});

test('failed fields retain the current asset and can be retried without duplicate downloads', async () => {
  const pending = deferred();
  let attempts = 0;
  const selection = new WorldSelection(id => {
    if (id === 'ready') return {id};
    attempts++;
    if (attempts === 1) return pending.promise;
    return {id};
  }, () => {});
  await selection.select('ready');
  const stale = selection.select('broken');
  const latest = selection.select('broken');
  pending.reject(new Error('Download failed'));
  assert.equal(await stale, false);
  await assert.rejects(latest, /Download failed/);
  assert.equal(selection.current, 'ready');
  assert.equal(selection.requested, 'ready');
  assert.equal(attempts, 1);
  assert.equal(await selection.select('broken'), true);
  assert.equal(attempts, 2);
});

test('moving calibrated camera interpolates metric translation and the shortest rotation', () => {
  const frames = [{t: 0, c2w: matrix(0, 179 * Math.PI / 180)}, {t: 2, c2w: matrix(10, -179 * Math.PI / 180)}];
  const pose = cameraPoseAt(frames, 1);
  near(pose.position.x, 5);
  near(pose.position.z, -.96);
  const right = new THREE.Vector3(1, 0, 0).applyQuaternion(pose.quaternion);
  near(right.x, -1);
  near(right.y, 0);
  assert.deepEqual(cameraPoseAt(frames, -1).position.toArray(), [0, 2, -.96]);
  assert.deepEqual(cameraPoseAt(frames, 3).position.toArray(), [10, 2, -.96]);
});

test('OpenCV projection respects each lens and off-center principal point', () => {
  const K = [[700, 0, 310], [0, 710, 195], [0, 0, 1]];
  const projection = calibratedProjection(K, 640, 416, .08, 1000);
  // OpenCV point [1, .5, 10] becomes Three camera [1, -.5, -10].
  const ndc = new THREE.Vector3(1, -.5, -10).applyMatrix4(projection);
  near((ndc.x + 1) * 640 / 2, 380);
  near((1 - ndc.y) * 416 / 2, 230.5);
});

test('one rigid actor keeps measured heading, centered ground and genuine visibility gaps', () => {
  const track = {samples: [{t: 0, position: [20, 1, -.96], yaw: Math.PI / 2},
    {t: .4, position: [22, 1, -.96], yaw: Math.PI / 2}, {t: 4, position: [40, 1, -.96], yaw: Math.PI / 2}]};
  const pose = poseAt(track, .2, .8);
  assert.deepEqual(pose.position, [21, 1, -.96]);
  // Heading comes from observations, not from velocity, which here points +X.
  near(pose.yaw, Math.PI / 2);
  assert.equal(poseAt(track, 2, .8), null);
  assert.equal(poseAt(track, 4, .8).position[0], 40);
  assert.equal(poseAt(track, 4.001, .8), null);
});

test('follow camera retains its orbit offset and holds during a missing actor interval', () => {
  const camera = [40, -4, 3], target = [48, 0, 1];
  const offset = camera.map((value, i) => value - target[i]);
  const follow = new FollowAnchor();
  for (const position of [[50, 1, 1], [53, 1.5, 1], null, [57, 2, 1]]) {
    const before = [...camera];
    const delta = follow.step(position, target);
    for (let i=0; i<3; i++) {camera[i] += delta[i]; target[i] += delta[i];}
    assert.deepEqual(camera.map((value, i) => value-target[i]), offset);
    if (!position) assert.deepEqual(camera, before);
  }
  // User orbit/pan changes are retained: only actor translation is applied.
  camera[1] -= 5;
  const delta = follow.step([59, 2, 1], target);
  assert.deepEqual(delta, [2, 0, 0]);
  assert.equal(camera[1]-target[1], -9);
});

test('sub-three-millisecond endpoint offsets do not hide actors at clip boundaries', () => {
  const track = {samples: [{t: .0018}, {t: 23.9991}]};
  assert.equal(observationTime(track, 0, 24), .0018);
  assert.equal(observationTime(track, 24, 24), 23.9991);
  assert.equal(observationTime(track, 12, 24), 12);
  const short = {samples: [{t: .2}, {t: 23.8}]};
  assert.equal(observationTime(short, 0, 24), 0);
  assert.equal(observationTime(short, 24, 24), 24);
});

test('standalone Standard hides intermediate fields and keeps refinement status', () => {
  for (const refined of [false, true]) {
    const data = {worlds: [{id: 'worldlabs', name: 'R9 Standard'},
      {id: 'route-draft'}, {id: 'combined-draft'}, ...(refined ? [{id: 'combined-refined'}] : [])]};
    assert.deepEqual(worldPresentation(data), {choices: [{id: 'worldlabs', name: 'R9 Standard',
      status: refined ? 'Refined' : 'Draft preview'}], fallback: 'worldlabs'});
  }
});
