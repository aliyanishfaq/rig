import * as THREE from 'three';

const cameraAxes = new THREE.Matrix4().makeRotationX(Math.PI);

export function cameraMatrix(c2w) {
  return new THREE.Matrix4().set(...c2w.flat()).multiply(cameraAxes);
}

export function cameraPoseAt(frames, time) {
  let low = 0, high = frames.length - 1;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (frames[middle].t < time) low = middle + 1;
    else high = middle;
  }
  const a = frames[Math.max(0, low - 1)], b = frames[low];
  const fraction = a.t === b.t ? 0 : THREE.MathUtils.clamp((time - a.t) / (b.t - a.t), 0, 1);
  const am = cameraMatrix(a.c2w), bm = cameraMatrix(b.c2w);
  return {
    position: new THREE.Vector3().setFromMatrixPosition(am).lerp(new THREE.Vector3().setFromMatrixPosition(bm), fraction),
    quaternion: new THREE.Quaternion().setFromRotationMatrix(am).slerp(new THREE.Quaternion().setFromRotationMatrix(bm), fraction),
  };
}

export function calibratedProjection(K, width, height, near, far) {
  return new THREE.Matrix4().makePerspective(
    -near * K[0][2] / K[0][0], near * (width - K[0][2]) / K[0][0],
    near * K[1][2] / K[1][1], -near * (height - K[1][2]) / K[1][1], near, far,
  );
}
