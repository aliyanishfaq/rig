export const CAMERAS = ['front', 'back', 'left_pillar', 'right_pillar', 'left_repeater', 'right_repeater'];
export const cameraLabel = camera => camera.replaceAll('_', ' ').replace(/^./, char => char.toUpperCase());
export const seconds = value => Date.parse(value) / 1000;
export function buildTracks(event, clips) {
  const origin = seconds(event.start_utc);
  const tracks = Object.fromEntries(CAMERAS.map(camera => [camera, []]));
  for (const segment of event.segments) {
    for (const [camera, id] of Object.entries(segment.camera_clip_ids)) {
      const clip = clips[id];
      if (!clip) continue;
      const start = seconds(clip.capture_start_utc) - origin;
      tracks[camera].push({...clip, start, end: start + (clip.duration_seconds || 0), segmentId: segment.id});
    }
  }
  for (const track of Object.values(tracks)) track.sort((a,b) => a.start-b.start);
  return tracks;
}
export function clipAt(track, time) {
  // Prefer the newest recording if neighboring clips overlap slightly.
  for (let i = track.length-1; i >= 0; i--) {
    if (track[i].start <= time && time < track[i].end) return track[i];
  }
  return null;
}
export function durationLabel(value) {
  const total = Math.max(0, Math.floor(value));
  return `${Math.floor(total/60)}:${String(total%60).padStart(2,'0')}`;
}
