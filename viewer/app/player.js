import {CAMERAS, cameraLabel, buildTracks, clipAt, seconds} from './timeline.js';

/** One owner controls the event clock and every camera's media element. */
export class SynchronizedPlayer {
  constructor(container, onUpdate) {
    this.onUpdate = onUpdate;
    this.time = 0;
    this.duration = 0;
    this.speed = 1;
    this.playing = false;
    this.buffering = false;
    this.lastTick = 0;
    this.frame = null;
    this.views = CAMERAS.map(camera => {
      const card = document.createElement('figure');
      card.className = 'camera';
      const video = document.createElement('video');
      video.muted = true;
      video.playsInline = true;
      video.preload = 'auto';
      video.disablePictureInPicture = true;
      video.setAttribute('aria-label', cameraLabel(camera));
      const overlay = document.createElement('div');
      overlay.className = 'overlay';
      const caption = document.createElement('figcaption');
      const label = document.createElement('span');
      label.textContent = cameraLabel(camera);
      const badge = document.createElement('span');
      badge.className = 'badge';
      caption.append(label, badge);
      card.append(video, overlay, caption);
      container.append(card);
      const view = {camera, video, overlay, badge, clip: null, failed: false, pendingPlay: false, target: 0};
      video.addEventListener('error', () => {
        if (!view.clip) return;
        view.failed = true;
        overlay.textContent = 'Unable to decode this clip';
      });
      for (const event of ['loadeddata', 'canplay', 'seeked']) {
        video.addEventListener(event, () => { this.reconcile(false); this.publish(); });
      }
      video.addEventListener('loadedmetadata', () => {
        if (view.clip && Number.isFinite(video.duration)) video.currentTime = Math.min(view.target, Math.max(0, video.duration-0.01));
      });
      card.addEventListener('dblclick', () => {
        const operation = document.fullscreenElement ? document.exitFullscreen() : card.requestFullscreen();
        operation.catch(() => { this.message = 'Fullscreen is unavailable in this browser.'; this.publish(); });
      });
      return view;
    });
  }

  select(event, clips) {
    this.pause();
    this.event = event;
    this.tracks = buildTracks(event, clips);
    this.duration = seconds(event.end_utc) - seconds(event.start_utc);
    this.time = 0;
    this.message = '';
    this.reconcile(true);
    this.publish();
  }

  seek(time) {
    this.time = Math.max(0, Math.min(time, this.duration));
    this.lastTick = performance.now();
    this.message = '';
    this.reconcile(true);
    this.publish();
  }

  setSpeed(speed) {
    this.speed = speed;
    this.lastTick = performance.now();
    for (const view of this.views) view.video.playbackRate = speed;
    this.publish();
  }

  play() {
    if (!this.event) return;
    if (this.time >= this.duration) this.seek(0);
    this.playing = true;
    this.message = '';
    this.lastTick = performance.now();
    this.reconcile(true);
    this.schedule();
    this.publish();
  }

  pause() {
    this.playing = false;
    if (this.frame !== null) cancelAnimationFrame(this.frame);
    this.frame = null;
    for (const view of this.views) view.video.pause();
    this.publish();
  }

  schedule() {
    if (this.frame !== null || !this.playing) return;
    this.frame = requestAnimationFrame(now => {
      this.frame = null;
      // Buffering freezes the common clock; every available view resumes together.
      const ready = this.views.every(v => !v.clip || v.failed || (v.video.readyState >= 3 && !v.video.seeking));
      if (ready && !this.buffering) this.time = Math.min(this.duration, this.time + Math.min((now-this.lastTick)/1000, 0.25)*this.speed);
      this.lastTick = now;
      this.reconcile(false);
      if (this.time >= this.duration) this.pause();
      this.publish();
      this.schedule();
    });
  }

  reconcile(forceSeek) {
    if (!this.tracks) return;
    for (const view of this.views) {
      const clip = clipAt(this.tracks[view.camera], this.time);
      const target = clip ? this.time - clip.start : 0;
      view.target = target;
      if (clip?.id !== view.clip?.id) {
        view.video.pause();
        view.clip = clip;
        view.failed = false;
        view.pendingPlay = false;
        if (clip) {
          view.video.src = `/media/${clip.id}`;
          view.video.load();
        } else {
          view.video.removeAttribute('src');
          view.video.load();
        }
        forceSeek = true;
      }
      if (!clip) {
        view.overlay.textContent = 'No recording at this time';
        view.badge.textContent = 'GAP / MISSING VIEW';
        continue;
      }
      view.badge.textContent = clip.group === 'Recovery' ? 'RECOVERED · INFERRED ANGLE' : 'ORIGINAL';
      if (clip.quality_flags.includes('visible_corruption_in_one_second_thumbnail')) view.badge.textContent += ' · CORRUPTION';
      if (view.failed) continue;
      if (view.video.readyState >= 1 && !view.video.seeking && (forceSeek || Math.abs(view.video.currentTime-target) > 0.18)) {
        const maximum = Number.isFinite(view.video.duration) ? Math.max(0, view.video.duration-0.01) : target;
        if (Math.abs(view.video.currentTime-Math.min(target, maximum)) > 0.04) view.video.currentTime = Math.min(target, maximum);
      }
      view.overlay.textContent = view.video.readyState < 2 ? 'Loading camera…' : '';
      view.video.playbackRate = this.speed;
    }
    this.buffering = this.views.some(v => v.clip && !v.failed && (v.video.readyState < 3 || v.video.seeking));
    for (const view of this.views) {
      if (!this.playing || this.buffering || !view.clip || view.failed) {
        view.video.pause();
      } else if (view.video.paused && !view.pendingPlay) {
        view.pendingPlay = true;
        const clipId = view.clip.id;
        view.video.play().catch(error => {
          if (view.clip?.id !== clipId || error.name === 'AbortError') return;
          this.message = `Playback stopped: ${error.message}`;
          this.pause();
        }).finally(() => { view.pendingPlay = false; });
      }
    }
  }

  publish() {
    this.onUpdate?.({time:this.time, duration:this.duration, playing:this.playing, buffering:this.buffering, message:this.message || ''});
  }
}
