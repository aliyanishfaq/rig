/** Each displayed pose is supported by neighboring observations of this track. */
export function poseAt(track, time, maxGap) {
  const samples = track.samples;
  if (!samples.length || time < samples[0].t || time > samples.at(-1).t) return null;
  let low = 0;
  let high = samples.length - 1;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (samples[middle].t < time) low = middle + 1;
    else high = middle;
  }
  const right = samples[low];
  if (right.t === time) return { position: right.position, yaw: right.yaw ?? 0 };
  const left = samples[low - 1];
  const interval = right.t - left.t;
  if (interval > maxGap) return null;
  const fraction = (time - left.t) / interval;
  const yaw = left.yaw ?? 0;
  const delta = (right.yaw ?? 0) - yaw;
  return {
    position: left.position.map((value, axis) => value + (right.position[axis] - value) * fraction),
    yaw: yaw + Math.atan2(Math.sin(delta), Math.cos(delta)) * fraction,
  };
}
