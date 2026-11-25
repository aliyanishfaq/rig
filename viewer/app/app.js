import {SynchronizedPlayer} from './player.js';
import {seconds, durationLabel} from './timeline.js';

const element = id => document.getElementById(id);
const localDate = new Intl.DateTimeFormat('en-CA', {timeZone:'America/Los_Angeles', year:'numeric',month:'2-digit',day:'2-digit'});
const clock = new Intl.DateTimeFormat('en-US', {timeZone:'America/Los_Angeles',hour:'numeric',minute:'2-digit',second:'2-digit'});
const dateTitle = new Intl.DateTimeFormat('en-US', {timeZone:'America/Los_Angeles',month:'long',day:'numeric',year:'numeric'});
let catalog;
let selected;
let segmentButtons = [];
let lastPaint = 0;
const player = new SynchronizedPlayer(element('cameras'), state => {
  element('play').textContent = state.playing ? 'Pause' : 'Play';
  if (state.playing && performance.now()-lastPaint < 90) return;
  lastPaint = performance.now();
  element('seek').value = state.time;
  element('elapsed').textContent = durationLabel(state.time);
  element('duration').textContent = durationLabel(state.duration);
  element('playback-status').textContent = state.message || (state.playing ? state.buffering ? 'Buffering cameras together…' : 'Playing · synchronized clock' : 'Paused');
  if (selected) {
    element('wall-clock').textContent = clock.format(new Date((seconds(selected.start_utc)+state.time)*1000)) + ' PST';
    for (const {button,start,end} of segmentButtons) button.classList.toggle('active', state.time >= start && state.time < end);
  }
});

function hasRecovery(event) { return event.segments.some(s => s.sources.includes('Recovery')); }
function location(event) {
  const id = Object.values(event.segments[0]?.camera_clip_ids || {})[0];
  const tags = catalog.clips[id]?.location_tags || {};
  return [tags.title,tags.comment].filter(Boolean).join(' · ');
}
function renderEvents() {
  const search = element('search').value.trim().toLowerCase();
  const date = element('date').value;
  const type = element('type').value;
  const events = catalog.events.filter(event => {
    const isSentry = event.kind === 'original_sentry_event';
    return (!date || localDate.format(new Date(event.start_utc)) === date)
      && (!type || (type === 'sentry' && isSentry) || (type === 'session' && !isSentry) || (type === 'recovered' && hasRecovery(event)))
      && (!search || `${event.id} ${event.start_local} ${location(event)}`.toLowerCase().includes(search));
  }).sort((a,b)=>seconds(b.start_utc)-seconds(a.start_utc));
  element('count').textContent = `${events.length} of ${catalog.events.length} events`;
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const button = document.createElement('button');
    button.className = 'event' + (selected?.id === event.id ? ' active' : '');
    button.setAttribute('aria-pressed', String(selected?.id === event.id));
    const title = document.createElement('strong');
    title.textContent = `${localDate.format(new Date(event.start_utc))} · ${clock.format(new Date(event.start_utc))}`;
    const details = document.createElement('span');
    details.textContent = `${event.kind === 'original_sentry_event' ? 'Sentry' : 'Recording'} · ${durationLabel(seconds(event.end_utc)-seconds(event.start_utc))} · ${event.segments.length} segments`;
    const place = document.createElement('span');
    place.textContent = location(event);
    button.append(title,details,place);
    if (hasRecovery(event)) {
      const badge = document.createElement('em');
      badge.textContent = 'Includes recovered footage';
      button.append(badge);
    }
    button.addEventListener('click',()=>selectEvent(event));
    fragment.append(button);
  }
  if (!events.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = 'No events match these filters.';
    fragment.append(empty);
  }
  element('events').replaceChildren(fragment);
}

function selectEvent(event) {
  selected = event;
  history.replaceState(null,'',`#${encodeURIComponent(event.id)}`);
  element('kind').textContent = event.kind === 'original_sentry_event' ? 'SENTRY EVENT' : 'CONTINUOUS RECORDING · INFERRED SESSION';
  element('title').textContent = dateTitle.format(new Date(event.start_utc));
  element('subtitle').textContent = `${clock.format(new Date(event.start_utc))} – ${clock.format(new Date(event.end_utc))} PST · ${location(event)}`;
  const messages = [];
  if (hasRecovery(event)) messages.push('Includes recovered footage. Recovered camera labels are visually inferred; damaged views remain unavailable.');
  if (event.segments.some(s => s.missing_cameras.length)) messages.push('Some segments have missing camera views.');
  if (event.segments.some(s => s.embedded_start_spread_seconds > 0)) messages.push('Camera start times differ; the timeline applies their recorded offsets.');
  if (event.unavailable_clip_ids.length) messages.push('The encrypted event-summary video was unavailable; individual camera recordings are shown.');
  element('notice').textContent = messages.join(' ');
  element('seek').max = seconds(event.end_utc)-seconds(event.start_utc);
  element('segment-count').textContent = `${event.segments.length} segments · click to jump`;
  segmentButtons = event.segments.map((segment,index) => {
    const button = document.createElement('button');
    const start = seconds(segment.start_utc)-seconds(event.start_utc);
    const end = seconds(segment.end_utc)-seconds(event.start_utc);
    button.textContent = `${String(index+1).padStart(2,'0')} · ${clock.format(new Date(segment.start_utc))}${segment.sources.includes('Recovery') ? ' ↺' : ''}`;
    button.title = `${Object.keys(segment.camera_clip_ids).length}/6 camera views${segment.missing_cameras.length ? ' · missing: '+segment.missing_cameras.join(', ') : ''}`;
    button.addEventListener('click',()=>player.seek(start));
    return {button,start,end};
  });
  element('segments').replaceChildren(...segmentButtons.map(s=>s.button));
  player.select(event,catalog.clips);
  renderEvents();
}

function jumpSegment(direction) {
  const points = segmentButtons.map(s=>s.start);
  const target = direction > 0 ? points.find(t=>t > player.time+0.1) : points.reverse().find(t=>t < player.time-0.5);
  player.seek(target ?? (direction > 0 ? player.duration : 0));
}
for (const id of ['search','date','type']) element(id).addEventListener(id === 'search' ? 'input' : 'change',renderEvents);
element('play').addEventListener('click',()=>player.playing ? player.pause() : player.play());
element('seek').addEventListener('input',event=>player.seek(Number(event.target.value)));
element('speed').addEventListener('change',event=>player.setSpeed(Number(event.target.value)));
element('backward').addEventListener('click',()=>player.seek(player.time-10));
element('forward').addEventListener('click',()=>player.seek(player.time+10));
element('previous').addEventListener('click',()=>jumpSegment(-1));
element('next').addEventListener('click',()=>jumpSegment(1));
document.addEventListener('keydown',event=>{
  if (['INPUT','SELECT','TEXTAREA','BUTTON'].includes(event.target.tagName)) return;
  if (event.code === 'Space') { event.preventDefault(); player.playing ? player.pause() : player.play(); }
  if (event.code === 'ArrowLeft') { event.preventDefault(); player.seek(player.time-10); }
  if (event.code === 'ArrowRight') { event.preventDefault(); player.seek(player.time+10); }
});
document.addEventListener('visibilitychange',()=>{if (document.hidden) player.pause();});
window.addEventListener('pagehide',()=>player.pause());

async function initialize() {
  const response = await fetch('/api/catalog');
  if (!response.ok) throw new Error(`Cannot load archive (${response.status})`);
  catalog = await response.json();
  for (const date of [...new Set(catalog.events.map(e=>localDate.format(new Date(e.start_utc))))].sort().reverse()) {
    const option = document.createElement('option'); option.value = date; option.textContent = date; element('date').append(option);
  }
  const fromLink = catalog.events.find(e=>e.id === decodeURIComponent(locationHash()));
  selectEvent(fromLink || catalog.events.find(e=>e.id === 'recording-session-001') || catalog.events[0]);
}
function locationHash() { return window.location.hash.slice(1); }
initialize().catch(error=>{element('title').textContent='Unable to open archive';element('notice').textContent=error.message;});
