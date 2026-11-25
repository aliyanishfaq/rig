import * as THREE from 'three';

export async function readAsset(url, format) {
  const response = await fetch(url);
  if (!response.ok)
    throw new Error(`Could not load ${new URL(url, location.href).pathname} (${response.status})`);
  return format === 'json' ? response.json() : response.arrayBuffer();
}

function interleavedGeometry(values, stride, attribute, size) {
  const geometry = new THREE.BufferGeometry();
  const buffer = new THREE.InterleavedBuffer(values, stride);
  geometry.setAttribute('position', new THREE.InterleavedBufferAttribute(buffer, 3, 0));
  geometry.setAttribute(attribute, new THREE.InterleavedBufferAttribute(buffer, size, 3));
  return geometry;
}

async function texturedMesh(base, patch, overlay = false) {
  const [vertices, indices, map] = await Promise.all([
    readAsset(base + patch.vertices),
    readAsset(base + patch.indices),
    new THREE.TextureLoader().loadAsync(base + patch.texture),
  ]);
  const geometry = interleavedGeometry(new Float32Array(vertices), 5, 'uv', 2);
  geometry.setIndex(new THREE.BufferAttribute(new Uint32Array(indices), 1));
  map.colorSpace = THREE.SRGBColorSpace;
  return new THREE.Mesh(
    geometry,
    new THREE.MeshBasicMaterial({
      map,
      side: THREE.DoubleSide,
      polygonOffset: overlay,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    }),
  );
}

export async function loadRoad(base, patches) {
  const group = new THREE.Group();
  // A small request window keeps texture decode from monopolizing the browser.
  for (let start = 0; start < patches.length; start += 5) {
    const meshes = await Promise.all(
      patches.slice(start, start + 5).map((patch) => texturedMesh(base, patch)),
    );
    group.add(...meshes);
  }
  return group;
}

export async function loadCar(base, track) {
  const geometry = interleavedGeometry(new Float32Array(await readAsset(base + track.shape)), 6, 'color', 3);
  if (track.triangles && track.index_count) {
    geometry.setIndex(new THREE.BufferAttribute(new Uint32Array(await readAsset(base + track.triangles)), 1));
    const body = new THREE.Mesh(
      geometry,
      new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.DoubleSide }),
    );
    if (track.texture_patch) body.add(await texturedMesh(base, track.texture_patch, true));
    return body;
  }
  return new THREE.Points(
    geometry,
    new THREE.PointsMaterial({ size: 3, sizeAttenuation: false, vertexColors: true }),
  );
}
