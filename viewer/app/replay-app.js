import { readAsset } from './replay-assets.js';
import { ReplayReference } from './replay-reference.js';
import { ReplayScene } from './replay-scene.js';

const element = (id) => document.getElementById(id);
async function initialize() {
  const { base } = await readAsset('/api/replay', 'json');
  const [manifest, observations, referenceManifest] = await Promise.all([
    readAsset(base + 'scene.json', 'json'),
    readAsset(base + 'observations.json', 'json'),
    readAsset(base + 'reference/manifest.json', 'json'),
  ]);
  const scene = new ReplayScene(element('viewport'));
  await scene.load(base, manifest);
  const reference = new ReplayReference(
    element('reference'),
    element('detections'),
    referenceManifest.cameras,
    observations,
    base,
    scene.tracks,
  );
  const cameraSelect = element('camera');
  for (const camera of Object.keys(referenceManifest.cameras)) {
    const label = camera.replaceAll('_', ' ');
    cameraSelect.add(new Option(label[0].toUpperCase() + label.slice(1), camera));
  }
  cameraSelect.value = 'front';
  reference.select(cameraSelect.value);
  let time = 0;
  let playing = false;
  let lastTick = 0;
  let animation = null;
  const duration = manifest.duration_seconds;
  const timeline = element('timeline');
  timeline.max = duration;
  function draw() {
    const count = scene.showTime(time);
    element('coverage').textContent =
      `${count} active 3D vehicle ${count === 1 ? 'track' : 'tracks'} · ${observations.sample_rate} tracking samples/s`;
    timeline.value = time;
    element('time').textContent = `${time.toFixed(2)} / ${duration} s`;
    reference.sync(time);
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(animation);
    animation = null;
    element('play').textContent = 'Play';
  }
  function tick(now) {
    if (!playing) return;
    time = Math.min(duration, time + (now - lastTick) * 0.001 * Number(element('speed').value));
    lastTick = now;
    if (time === duration) pause();
    draw();
    if (playing) animation = requestAnimationFrame(tick);
  }
  function seek(target) {
    time = Math.min(duration, Math.max(0, target));
    pause();
    draw();
  }
  element('play').onclick = () => {
    if (playing) {
      pause();
      return;
    }
    if (time === duration) seek(0);
    playing = true;
    lastTick = performance.now();
    element('play').textContent = 'Pause';
    draw();
    animation = requestAnimationFrame(tick);
  };
  timeline.oninput = () => seek(Number(timeline.value));
  element('previous').onclick = () =>
    seek((Math.ceil(time * observations.sample_rate - 1e-8) - 1) / observations.sample_rate);
  element('next').onclick = () =>
    seek((Math.floor(time * observations.sample_rate + 1e-8) + 1) / observations.sample_rate);
  cameraSelect.onchange = () => {
    reference.select(cameraSelect.value);
    if (scene.cameraName) scene.inspectCamera(cameraSelect.value);
    reference.sync(time);
  };
  const trackSelect = element('vehicle');
  const entries = [...scene.tracks].sort(
    (a, b) =>
      b.track.cameras.length - a.track.cameras.length || b.track.samples.length - a.track.samples.length,
  );
  for (const { track } of entries) {
    const cameras = track.cameras.map((name) => name.replaceAll('_', ' ')).join(' + ');
    trackSelect.add(new Option(track.id.replace('vehicle-', 'Vehicle ') + ' · ' + cameras, track.id));
  }
  function inspectTrack(id) {
    const entry = entries.find(({ track }) => track.id === id);
    if (!entry) return;
    const ref = entry.track.preferred_view ?? entry.track.reference;
    cameraSelect.value = ref.camera;
    reference.select(ref.camera);
    seek(ref.t);
    scene.follow(entry);
    const descriptions = {
      'silhouette visual hull': 'Volume estimated from silhouettes. Grey areas lack a measured texture.',
      'observed image cutout': 'Flat silhouette from one recorded view.',
      'observed depth surface': 'Depth estimated on the visible side of the vehicle.',
    };
    element('shape').textContent = descriptions[entry.track.representation] ?? entry.track.representation;
  }
  trackSelect.onchange = () => {
    if (trackSelect.value) inspectTrack(trackSelect.value);
    else {
      scene.overview();
      element('shape').textContent = '';
    }
  };
  element('overview').onclick = () => {
    trackSelect.value = '';
    element('shape').textContent = '';
    scene.overview();
  };
  element('camera-view').onclick = () => {
    trackSelect.value = '';
    element('shape').textContent = '';
    scene.inspectCamera(cameraSelect.value);
  };
  element('calibration').textContent = manifest.calibration_summary;
  element('loading').textContent = '';
  for (const control of document.querySelectorAll('button, select, input')) control.disabled = false;
  window.addEventListener('pagehide', (event) => {
    pause();
    if (!event.persisted) scene.dispose();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) pause();
  });
  draw();
  const vehicle = new URLSearchParams(location.search).get('vehicle');
  if (vehicle && entries.some(({ track }) => track.id === vehicle)) {
    trackSelect.value = vehicle;
    inspectTrack(vehicle);
  }
}
initialize().catch((error) => {
  element('loading').textContent = error.message;
});
