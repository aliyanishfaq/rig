/** Present recipe choices without changing the full inspection asset bank. */
export function worldPresentation(data) {
  const worlds = data.worlds;
  const find = id => worlds.find(world => world.id === id);
  const composite = find('composite-refined') ?? find('composite-draft');
  const r9 = find('r9-combined-refined') ?? find('r9-combined-draft');
  const main = find('worldlabs');
  if (composite && r9 && main) {
    return {
      choices: [
        {id: r9.id, name: 'R9 Standard', status: r9.id === 'r9-combined-refined' ? 'Refined' : 'Draft preview'},
        {id: main.id, name: 'R9 Ultra', status: composite.id === 'composite-refined' ? 'Refined' : 'Draft preview'},
      ],
      fallback: main.id,
    };
  }
  if (main?.name === 'R9 Standard') {
    return {choices: [{id: main.id, name: 'R9 Standard',
      status: find('combined-refined') ? 'Refined' : 'Draft preview'}], fallback: main.id};
  }
  return {choices: worlds.map(({id, name}) => ({id, name, status: null})), fallback: worlds[0]?.id};
}

/** Ordinary viewer URLs cannot select hidden intermediate fields. */
export function presentationWorldId(presentation, requested) {
  return presentation.choices.some(world => world.id === requested) ? requested : presentation.fallback;
}

/** Playback and field selection stay independent of the camera and actor assets. */
export class Playback {
  constructor(duration, start = 0, loop = false) {
    this.duration = duration;
    this.time = Math.min(duration, Math.max(0, start));
    this.playing = false;
    this.loop = loop;
  }

  scrub(time) {
    this.playing = false;
    this.time = Math.min(this.duration, Math.max(0, Number(time)));
  }

  toggle() {
    if (!this.playing && this.time >= this.duration) this.time = 0;
    this.playing = !this.playing;
  }

  advance(seconds) {
    if (!this.playing) return false;
    const next = this.time + Math.max(0, seconds);
    this.time = this.loop ? next % this.duration : Math.min(this.duration, next);
    if (!this.loop && this.time === this.duration) this.playing = false;
    return true;
  }
}

/** Hold only tiny exposure offsets at the replay's own two boundaries. */
export function observationTime(track, time, duration, tolerance = .003) {
  const first = track.samples[0].t, last = track.samples.at(-1).t;
  if (time < first && first <= tolerance && time >= 0) return first;
  if (time > last && last >= duration - tolerance && time <= duration) return last;
  return time;
}

/** Translate a follow camera; never rotate it or invent a pose in a gap. */
export class FollowAnchor {
  constructor(position = null) { this.position = position ? [...position] : null; }
  step(position, fallbackTarget) {
    if (!position) return [0, 0, 0];
    const previous = this.position ?? fallbackTarget;
    const delta = position.map((value, axis) => value - previous[axis]);
    this.position = [...position];
    return delta;
  }
}

/** A late download cannot replace a newer selection or hide the current field. */
export class WorldSelection {
  constructor(load, activate) {
    this.load = load;
    this.activate = activate;
    this.current = null;
    this.requested = null;
    this.version = 0;
    this.assets = new Map();
    this.pending = new Map();
  }

  async select(id) {
    const version = ++this.version;
    this.requested = id;
    try {
      let asset = this.assets.get(id);
      if (!asset) {
        let pending = this.pending.get(id);
        if (!pending) {
          pending = Promise.resolve().then(() => this.load(id)).then(value => {
            this.assets.set(id, value);
            return value;
          });
          this.pending.set(id, pending);
          pending.then(() => this.pending.delete(id), () => this.pending.delete(id));
        }
        asset = await pending;
      }
      if (version !== this.version) return false;
      this.activate(asset, id);
      this.current = id;
      return true;
    } catch (error) {
      if (version !== this.version) return false;
      this.requested = this.current;
      throw error;
    }
  }
}
