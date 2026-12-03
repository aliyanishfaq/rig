import { MovingWorld } from './scene.js';
import { Playback, worldPresentation, presentationWorldId } from './state.js';

const $ = selector => document.querySelector(selector);
const status = $('#status'), pressed = new Set();
const cameraNames = {front: 'Front', back: 'Rear', left_pillar: 'Left pillar', right_pillar: 'Right pillar', left_repeater: 'Left rear', right_repeater: 'Right rear'};
let data, presentation, street, playback, ready = false, selection = 0, resumeOnFocus = false;

function updateWorldStatus(id) {
  const phase = presentation.choices.find(world => world.id === id)?.status;
  $('#world-status').hidden = !phase;
  $('#world-status').textContent = phase ?? '';
}

function updateHelp() {
  $('#help').textContent = street.mode === 'follow'
    ? `${data.followLabel ?? 'Follow SUV'} · Drag to orbit · Scroll to approach · Pause to explore this instant`
    : street.mode === 'orbit'
      ? 'Drag to orbit · Right-drag to move · Scroll to approach · WASD to travel · Q/E to rise or descend'
      : 'Moving with the car · Choose Free orbit to explore';
}

function updateTime() {
  $('#scrub').value = playback.time;
  $('#time').value = `${playback.time.toFixed(2)} / ${data.duration.toFixed(2)} s`;
  $('#play').textContent = playback.playing ? 'Pause' : 'Play';
  $('#play').setAttribute('aria-pressed', String(playback.playing));
  street.setTime(playback.time);
}

async function selectWorld(id) {
  id = presentationWorldId(presentation, id);
  const token = ++selection, world = presentation.choices.find(item => item.id === id);
  status.hidden = false;
  status.textContent = `Opening ${world.name}…`;
  try {
    const activated = await street.worlds.select(id);
    if (!activated || token !== selection) return;
    $('#world').value = id;
    updateWorldStatus(id);
    status.hidden = true;
    const url = new URL(location.href);
    url.searchParams.set('world', id);
    history.replaceState(null, '', url);
    street.draw();
  } catch (error) {
    if (token !== selection) return;
    status.textContent = `Could not open ${world.name}. ${error.message}`;
    if (street.worlds.current) {
      $('#world').value = street.worlds.current;
      updateWorldStatus(street.worlds.current);
    }
    street.draw();
    console.error(error);
    throw error;
  }
}

document.addEventListener('keydown', event => {
  if (event.target.closest('input,select,button') || event.metaKey || event.ctrlKey || event.altKey || !ready) return;
  const key = event.key.toLowerCase();
  if (key === ' ' && !event.repeat) {
    event.preventDefault(); resumeOnFocus = false; playback.toggle(); updateTime();
  }
  if (key.length === 1 && 'wasdqe'.includes(key)) {pressed.add(key); event.preventDefault();}
});
document.addEventListener('keyup', event => pressed.delete(event.key.toLowerCase()));
function pauseAway() {
  pressed.clear();
  if (playback && street) {resumeOnFocus ||= playback.playing; playback.playing = false; updateTime();}
}
function resumeHere() {
  if (ready && !document.hidden && resumeOnFocus) {resumeOnFocus = false; playback.playing = true; updateTime();}
}
window.addEventListener('blur', pauseAway);
window.addEventListener('focus', resumeHere);
document.addEventListener('visibilitychange', () => {if (document.hidden) pauseAway(); else resumeHere();});

async function start() {
  const response = await fetch('./worlds.json', { cache: 'no-store' });
  if (!response.ok) throw new Error(`Unable to open this replay (HTTP ${response.status}).`);
  data = await response.json();
  presentation = worldPresentation(data);
  if (data.credits) {$('#credits').href = data.credits; $('#credits').hidden = false;}
  playback = new Playback(data.duration, data.start ?? 0, data.loop === true);
  street = new MovingWorld($('#viewport'), data, playback);
  $('#event').textContent = data.title;
  document.title = `Rig · ${data.title}`;
  for (const world of presentation.choices) $('#world').add(new Option(world.name, world.id));
  if (data.followActor) $('#view').add(new Option(data.followLabel ?? 'Follow SUV', 'follow'));
  for (const [id, camera] of Object.entries(data.cameras)) $('#view').add(new Option(camera.name ?? cameraNames[id] ?? id, id));
  for (const [index, view] of data.views.entries()) $('#view').add(new Option(view.name, `preset:${index}`));
  const request = new URLSearchParams(location.search).get('world') ?? data.defaultWorld;
  const initial = presentationWorldId(presentation, request);
  $('#world').value = initial;
  $('#scrub').max = data.duration;
  updateTime();
  await Promise.all([street.loadActors(), selectWorld(initial)]);
  if (data.initialView === 'follow' && data.followActor) {
    street.setMode('follow');
    $('#view').value = 'follow';
  }
  playback.playing = data.autoplay === true;
  updateTime();
  updateHelp();
  $('#world').onchange = event => {selectWorld(event.target.value).catch(() => {});};
  $('#view').onchange = event => {
    const value = event.target.value;
    if (value.startsWith('preset:')) {
      const view = data.views[Number(value.split(':')[1])];
      street.placeView(view);
      if (view.anchorActor === data.followActor && data.initialView === 'follow') {
        street.followOrbit = null;
        street.setMode('follow');
      }
      $('#view').value = street.mode;
    } else street.setMode(value);
    updateHelp();
  };
  $('#reset').onclick = () => {
    street.placeView(data.views[0]);
    if (data.initialView === 'follow') {
      street.followOrbit = null;
      street.setMode('follow');
    }
    $('#view').value = street.mode;
    updateHelp();
  };
  $('#play').onclick = () => {resumeOnFocus = false; playback.toggle(); updateTime();};
  $('#scrub').oninput = event => {resumeOnFocus = false; playback.scrub(event.target.value); updateTime();};
  for (const id of ['world', 'view', 'reset', 'play', 'scrub']) $('#'+id).disabled = false;
  ready = true;
  status.hidden = true;
  let last = performance.now();
  function tick(now) {
    const delta = Math.min(.1, Math.max(0, (now - last) / 1000));
    last = now;
    if (playback.advance(delta)) updateTime();
    street.travel(pressed, Math.min(.05, delta), Number($('#speed').value));
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

start().catch(error => {status.hidden = false; status.textContent = error.message; console.error(error);});
