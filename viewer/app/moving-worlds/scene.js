import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { SparkRenderer, SplatMesh } from './vendor/spark.module.js';
import { poseAt } from './replay-sampling.js';
import { cameraMatrix, cameraPoseAt, calibratedProjection } from './cameras.js';
import { WorldSelection, FollowAnchor, observationTime } from './state.js';

const up = new THREE.Vector3(0, 0, 1);

export class MovingWorld {
  constructor(host, data, playback) {
    this.host = host;
    this.data = data;
    this.playback = playback;
    this.time = playback.time;
    this.mode = 'orbit';
    this.follow = new FollowAnchor();
    this.tracks = [];
    this.debug = new URLSearchParams(location.search).has('debug');
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(data.background ?? '#17212c');
    this.camera = new THREE.PerspectiveCamera(65, 1, .08, 1000);
    this.camera.up.copy(up);
    // Match the capture renderer's clean mesh/vehicle edges while retaining
    // Spark's default Gaussian filter and the original persistent field.
    this.renderer = new THREE.WebGLRenderer({antialias: true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 1.6));
    host.append(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.minDistance = .1;
    this.controls.maxDistance = 500;
    this.controls.maxPolarAngle = Math.PI / 2 - .02;
    this.controls.screenSpacePanning = false;
    const ego = data.actors.find(actor => actor.id === data.egoActor);
    this.navigationFloor = ego?.samples.length
      ? Math.min(...ego.samples.map(sample => sample.position[2])) + .25 : null;
    this.controls.addEventListener('change', () => this.draw());
    this.scene.add(new SparkRenderer({renderer: this.renderer, onDirty: () => this.draw()}));
    const lighting = data.lighting ?? {};
    const skyLight = new THREE.HemisphereLight(lighting.skyColor ?? '#879ba9', lighting.groundColor ?? '#383329', lighting.ambientIntensity ?? .75);
    skyLight.position.copy(up);
    this.scene.add(skyLight);
    const sun = new THREE.DirectionalLight(lighting.sunColor ?? '#ffcca0', lighting.sunIntensity ?? 1.1);
    sun.position.fromArray(lighting.sunPosition ?? [-20, -15, 35]);
    this.scene.add(sun);
    this.worlds = new WorldSelection(async id => {
      const item = data.worlds.find(world => world.id === id);
      if (!item) throw new Error('Unknown world');
      const object = await this.loadAsset(item);
      if (item.worldFromAsset) object.applyMatrix4(new THREE.Matrix4().set(...item.worldFromAsset.flat()));
      object.visible = false;
      this.scene.add(object);
      return object;
    }, object => {
      for (const value of this.worlds.assets.values()) value.visible = value === object;
      this.draw();
    });
    this.placeView(data.views[0]);
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(host);
  }

  async loadAsset(item) {
    if (item.kind === 'glb') return (await new GLTFLoader().loadAsync(item.file)).scene;
    const mesh = new SplatMesh({url: item.file});
    try { await mesh.initialized; } catch (error) { mesh.dispose?.(); throw error; }
    return mesh;
  }

  async loadActors() {
    const tracks = await Promise.all(this.data.actors.map(async track => {
      const asset = await this.loadAsset(track);
      if (track.assetToLocal) asset.applyMatrix4(new THREE.Matrix4().set(...track.assetToLocal.flat()));
      const local = new THREE.Group();
      local.rotation.z = track.assetYaw ?? 0;
      local.add(asset);
      const object = new THREE.Group();
      object.visible = false;
      object.add(local);
      this.scene.add(object);
      return {track, object, asset};
    }));
    this.tracks = tracks;
    this.setTime(this.time);
  }

  setTime(time) {
    this.time = time;
    for (const {track, object} of this.tracks) {
      const pose = poseAt(track, observationTime(track, time, this.data.duration), track.maxGap ?? .8);
      object.visible = Boolean(pose) && !(track.id === this.data.egoActor && this.data.cameras[this.mode]);
      if (pose) {
        object.position.fromArray(pose.position);
        object.rotation.z = pose.yaw;
      }
    }
    if (this.data.cameras[this.mode]) this.placeRecorded();
    else if (this.mode === 'follow') this.followActor();
    this.draw();
  }

  saveOrbit() {
    this.orbit = {
      position: this.camera.position.clone(), quaternion: this.camera.quaternion.clone(),
      target: this.controls.target.clone(), fov: this.camera.fov,
    };
  }

  saveFollow() {
    this.followOrbit = {
      position: this.camera.position.clone(), quaternion: this.camera.quaternion.clone(),
      target: this.controls.target.clone(), fov: this.camera.fov,
      anchor: this.follow.position ? [...this.follow.position] : null,
    };
  }

  restoreOrbit(view) {
    this.camera.position.copy(view.position);
    this.camera.quaternion.copy(view.quaternion);
    this.camera.fov = view.fov;
    this.controls.target.copy(view.target);
  }

  followActor() {
    const subject = this.tracks.find(({track}) => track.id === this.data.followActor);
    let center = null;
    if (subject?.object.visible) {
      center = subject.object.position.toArray();
      center[2] += (subject.track.dimensions_m?.[2] ?? 1.5) * .5;
    }
    const delta = new THREE.Vector3().fromArray(this.follow.step(center, this.controls.target.toArray()));
    this.camera.position.add(delta);
    this.controls.target.add(delta);
    this.controls.update();
  }

  setMode(mode) {
    if (mode === this.mode) return;
    if (this.mode === 'orbit') this.saveOrbit();
    else if (this.mode === 'follow') this.saveFollow();
    this.mode = mode;
    this.controls.enabled = mode === 'orbit' || mode === 'follow';
    if (mode === 'orbit' && this.orbit) {
      this.restoreOrbit(this.orbit);
      this.controls.update();
    } else if (mode === 'follow') {
      const view = this.followOrbit ?? this.orbit;
      if (view) this.restoreOrbit(view);
      this.follow = new FollowAnchor(this.followOrbit?.anchor ?? null);
      this.followActor();
    }
    this.resize();
    this.setTime(this.time);
  }

  placeView(view) {
    if (this.mode === 'follow') this.saveFollow();
    this.mode = 'orbit';
    this.controls.enabled = true;
    const matrix = cameraMatrix(view.c2w);
    if (view.anchorActor) {
      const track = this.data.actors.find(item => item.id === view.anchorActor);
      const pose = track && poseAt(track, observationTime(track, this.time, this.data.duration), track.maxGap ?? .8);
      if (!pose) return;
      const anchor = new THREE.Matrix4().makeRotationZ(pose.yaw);
      anchor.setPosition(...pose.position);
      matrix.premultiply(anchor);
    }
    this.camera.position.setFromMatrixPosition(matrix);
    this.camera.quaternion.setFromRotationMatrix(matrix);
    this.camera.fov = view.fov ?? 65;
    const forward = new THREE.Vector3(0, 0, -1).applyQuaternion(this.camera.quaternion);
    this.controls.target.copy(this.camera.position).addScaledVector(forward, view.focusDistance ?? 12);
    this.controls.update();
    this.saveOrbit();
    this.resize();
    this.setTime(this.time);
  }

  placeRecorded() {
    const spec = this.data.cameras[this.mode];
    if (!spec) return;
    const pose = cameraPoseAt(spec.frames, this.time);
    this.camera.position.copy(pose.position);
    this.camera.quaternion.copy(pose.quaternion);
    this.camera.projectionMatrix.copy(calibratedProjection(spec.K, this.data.width, this.data.height, this.camera.near, this.camera.far));
    this.camera.projectionMatrixInverse.copy(this.camera.projectionMatrix).invert();
  }

  resize() {
    const width = Math.max(1, this.host.clientWidth), height = Math.max(1, this.host.clientHeight);
    const recorded = Boolean(this.data.cameras[this.mode]);
    const ratio = recorded ? this.data.width / this.data.height : width / height;
    const w = Math.min(width, height * ratio), h = w / ratio;
    this.renderer.setSize(Math.max(1, Math.round(w)), Math.max(1, Math.round(h)));
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    if (recorded) this.placeRecorded();
    this.draw();
  }

  travel(pressed, seconds, speed) {
    if (!this.controls.enabled || !pressed.size) return;
    const forward = this.camera.getWorldDirection(new THREE.Vector3());
    forward.z = 0;
    forward.normalize();
    const right = forward.clone().cross(up).normalize();
    const delta = forward.multiplyScalar(Number(pressed.has('w')) - Number(pressed.has('s')))
      .addScaledVector(right, Number(pressed.has('d')) - Number(pressed.has('a')));
    delta.z = Number(pressed.has('e')) - Number(pressed.has('q'));
    delta.normalize().multiplyScalar(seconds * speed);
    this.camera.position.add(delta);
    this.controls.target.add(delta);
    this.controls.update();
    this.draw();
  }

  draw() {
    // A flat-road lower bound keeps ordinary orbit/pan/travel above ground.
    // Calibrated camera poses remain exactly as recorded.
    if (this.controls.enabled && this.navigationFloor !== null) {
      const lift = Math.max(0, this.navigationFloor - this.camera.position.z);
      this.camera.position.z += lift;
      this.controls.target.z += lift;
    }
    if (this.pending !== undefined) return;
    this.pending = requestAnimationFrame(() => {
      this.pending = undefined;
      this.renderer.render(this.scene, this.camera);
      if (this.debug) this.host.dataset.state = JSON.stringify({
        time: this.time, playing: this.playback.playing, duration: this.data.duration,
        mode: this.mode, world: this.worlds.current, requestedWorld: this.worlds.requested,
        followActor: this.mode === 'follow' ? this.data.followActor : null,
        followAnchor: this.mode === 'follow' ? this.follow.position : null,
        camera: {position: this.camera.position.toArray(), quaternion: this.camera.quaternion.toArray(), projection: this.camera.projectionMatrix.toArray()},
        worlds: [...this.worlds.assets].map(([id, object]) => ({id, visible: object.visible, matrix: object.matrixWorld.toArray(), assetId: object.uuid})),
        actors: this.tracks.map(({track, object, asset}) => ({
          id: track.id, visible: object.visible, position: object.position.toArray(), yaw: object.rotation.z,
          matrix: object.matrixWorld.toArray(), assetMatrix: asset.matrixWorld.toArray(), assetId: asset.uuid,
        })),
      });
    });
  }
}
