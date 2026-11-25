// Use the standard Rig replay clock and camera controls with the two learned 3D fields.
import * as THREE from 'three';
import { SparkRenderer, SplatMesh } from './vendor/spark.module.js';
import { ReplayScene as MeshReplayScene } from './mesh-replay-scene.js';
import { readAsset } from './replay-assets.js';

export class ReplayScene extends MeshReplayScene {
  async load(base, manifest) {
    const field = await readAsset(base + 'fields.json', 'json');
    const background = new SplatMesh({ url: base + field.static });
    const vehicle = new SplatMesh({ url: base + field.actor });
    this.scene.background = new THREE.Color().setRGB(.13, .15, .18, THREE.SRGBColorSpace);
    this.spark = new SparkRenderer({
      renderer: this.renderer,
      onDirty: () => {
        if (!this.pendingFrame) this.pendingFrame = requestAnimationFrame(() => {
          this.pendingFrame = null;
          this.render();
        });
      },
    });
    await Promise.all([background.initialized, vehicle.initialized]);
    background.matrixAutoUpdate = false;
    background.matrix.fromArray(field.world_from_display.flat()).transpose().invert();
    background.matrixWorldNeedsUpdate = true;
    // The vehicle is stored in its own original Rig orientation, with distances in meters.
    vehicle.scale.setScalar(1 / field.meters_per_display_unit);
    const body = new THREE.Group();
    body.add(vehicle);
    this.scene.add(this.spark, background, body);
    this.fields = [background, vehicle];
    this.tracks = [{ track: field.track, object: body }];
    this.maxGap = field.max_gap;
    this.poses = manifest.poses;
    this.verticalFov = manifest.vertical_fov_degrees ?? {};
  }

  dispose() {
    this.spark.onDirty = undefined;
    cancelAnimationFrame(this.pendingFrame);
    for (const field of this.fields) {
      field.removeFromParent();
      field.dispose();
    }
    this.spark.removeFromParent();
    this.spark.dispose();
    super.dispose();
  }
}
