import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { loadCar, loadRoad, readAsset } from './replay-assets.js';
import { poseAt } from './replay-sampling.js';

export class ReplayScene {
  constructor(container) {
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#111823');
    this.camera = new THREE.PerspectiveCamera(53, 1, 0.025, 2000);
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(2, devicePixelRatio));
    container.append(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.addEventListener('change', () => this.render());
    this.controls.addEventListener('start', () => {
      this.cameraName = null;
    });
    this.tracks = [];
    this.resize = new ResizeObserver(() => {
      const { width, height } = container.getBoundingClientRect();
      if (width && height) {
        this.camera.aspect = width / height;
        this.camera.updateProjectionMatrix();
        this.renderer.setSize(width, height);
        this.render();
      }
    });
    this.resize.observe(container);
    this.overview();
  }
  async load(base, manifest) {
    const [surface, observations] = await Promise.all([
      readAsset(base + 'surfaces/manifest.json', 'json'),
      readAsset(base + 'tracks/manifest.json', 'json'),
    ]);
    this.maxGap = observations.max_interpolation_gap_seconds;
    const [road, tracks] = await Promise.all([
      loadRoad(base + 'surfaces/', surface.patches),
      Promise.all(observations.tracks.map(async (track) => ({ track, object: await loadCar(base, track) }))),
    ]);
    this.tracks = tracks;
    this.scene.add(road, ...tracks.map((entry) => entry.object));
    this.poses = manifest.poses;
    this.verticalFov = manifest.vertical_fov_degrees ?? {};
  }
  showTime(time) {
    this.time = time;
    let count = 0;
    for (const { track, object } of this.tracks) {
      const pose = poseAt(track, time, this.maxGap);
      object.visible = Boolean(pose);
      if (pose) {
        object.position.fromArray(pose.position);
        object.rotation.y = pose.yaw;
        if (this.followed === track.id && this.time !== this.lastTime) {
          const target = object.position.clone().add(new THREE.Vector3(0, 0.55, 0));
          this.camera.position.add(target.clone().sub(this.controls.target));
          this.controls.target.copy(target);
          this.controls.update();
        }
        count += 1;
      }
    }
    if (this.cameraName && time !== this.lastTime) this.moveToCamera(this.cameraName);
    this.lastTime = time;
    this.render();
    return count;
  }
  follow(entry) {
    const { object, track } = entry;
    const reference = track.reference.camera;
    this.cameraName = null;
    this.setFov(53);
    this.moveToCamera(reference);
    const target = object.position.clone().add(new THREE.Vector3(0, 0.55, 0));
    const offset = this.camera.position.clone().sub(target);
    offset.y = 0;
    offset.normalize().multiplyScalar(4.8);
    offset.y = 1.65;
    if (track.preferred_view) {
      offset.fromArray(track.preferred_view.direction).normalize();
      offset.applyAxisAngle(new THREE.Vector3(0, 1, 0), object.rotation.y).multiplyScalar(6);
    }
    this.camera.up.set(0, 1, 0);
    this.camera.position.copy(target).add(offset);
    this.controls.target.copy(target);
    this.controls.update();
    this.followed = track.id;
  }
  setFov(fov) {
    this.camera.fov = fov;
    this.camera.updateProjectionMatrix();
  }
  overview() {
    this.cameraName = null;
    this.setFov(53);
    this.followed = null;
    this.camera.up.set(0, 1, 0);
    this.camera.position.set(10, 7, 9);
    this.controls.target.set(0, -1, -11);
    this.controls.update();
  }
  inspectCamera(name) {
    this.followed = null;
    this.cameraName = name;
    this.setFov(this.verticalFov[name] ?? 53);
    this.moveToCamera(name);
  }
  moveToCamera(name) {
    const next = this.poses.findIndex((sample) => sample.t >= this.time);
    const end = next < 0 ? this.poses.length - 1 : next;
    const a = this.poses[Math.max(end - 1, 0)],
      b = this.poses[end];
    const fraction = b.t === a.t ? 0 : Math.min(1, Math.max(0, (this.time - a.t) / (b.t - a.t)));
    const between = (key) =>
      new THREE.Vector3()
        .fromArray(a.cameras[name][key])
        .lerp(new THREE.Vector3().fromArray(b.cameras[name][key]), fraction);
    this.camera.position.copy(between('position'));
    this.camera.up.copy(between('up')).normalize();
    this.controls.target.copy(between('target'));
    this.controls.update();
  }
  render() {
    this.renderer.render(this.scene, this.camera);
  }
  dispose() {
    this.controls.dispose();
    this.resize.disconnect();
    this.scene.traverse((object) => {
      object.geometry?.dispose();
      object.material?.map?.dispose();
      object.material?.dispose();
    });
    this.renderer.dispose();
  }
}
