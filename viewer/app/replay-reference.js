export class ReplayReference {
  constructor(image, overlay, cameras, observations, base, tracks) {
    this.image = image;
    this.context = overlay.getContext('2d');
    this.cameras = cameras;
    this.vehicleIds = new Map(tracks.flatMap(({ track }) => track.source_tracks.map((id) => [id, track.id])));
    this.observations = observations;
    this.base = base + 'reference/';
    this.sample = -1;
    this.generation = 0;
    this.cache = new Map();
    overlay.width = observations.width;
    overlay.height = observations.height;
  }
  select(name) {
    this.name = name;
    this.cache.clear();
    this.sample = -1;
  }
  preload(path) {
    if (!this.cache.has(path)) {
      const frame = new Image();
      frame.src = this.base + path;
      this.cache.set(path, frame);
    }
    return this.cache.get(path);
  }
  async sync(time) {
    const files = this.cameras[this.name];
    const sample = Math.min(files.length - 1, Math.round(time * this.observations.sample_rate));
    if (sample === this.sample) return;
    this.sample = sample;
    const generation = ++this.generation;
    const frame = this.preload(files[sample]);
    for (const path of files.slice(sample + 1, sample + 3)) this.preload(path);
    while (this.cache.size > 6) this.cache.delete(this.cache.keys().next().value);
    try {
      await frame.decode();
    } catch (error) {
      if (generation === this.generation)
        document.getElementById('loading').textContent = 'Camera frame could not load. Reload to retry.';
      return;
    }
    if (generation !== this.generation) return;
    this.image.src = frame.src;
    const { width, height } = this.observations;
    const context = this.context;
    context.clearRect(0, 0, width, height);
    context.lineWidth = 3;
    context.font = 'bold 23px system-ui';
    for (const [id, x1, y1, x2, y2] of this.observations.cameras[this.name][sample]) {
      const vehicleId = this.vehicleIds.get(id);
      const label = vehicleId
        ? 'V' + Number(vehicleId.split('-').at(-1))
        : '2D ' + Number(id.split('-').at(-1));
      context.strokeStyle = vehicleId ? '#72f3c5' : '#b8cedb';
      context.strokeRect(x1, y1, x2 - x1, y2 - y1);
      const top = Math.max(0, y1 - 25);
      context.fillStyle = '#132a26';
      context.fillRect(x1, top, context.measureText(label).width + 8, 25);
      context.fillStyle = '#b3ffe5';
      context.fillText(label, x1 + 4, top + 20);
    }
  }
}
