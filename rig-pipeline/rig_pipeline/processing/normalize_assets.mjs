// One-time normalization of pinned CC0 assets, independent of every drive.
// Decode meshopt; preserve detailed geometry/material parts; replace compressed
// baked textures with PBR material factors so offline replay needs no decoders.
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
const [project, input, output]=process.argv.slice(2);
const load=p=>import(pathToFileURL(path.join(project,'rig-pipeline/node_modules/three',p)));
const THREE=await load('build/three.module.js');
const {GLTFLoader}=await load('examples/jsm/loaders/GLTFLoader.js');
const {GLTFExporter}=await load('examples/jsm/exporters/GLTFExporter.js');
const {MeshoptDecoder}=await load('examples/jsm/libs/meshopt_decoder.module.js');
globalThis.FileReader=class{readAsArrayBuffer(blob){blob.arrayBuffer().then(x=>{this.result=x;this.onloadend?.();});}readAsDataURL(blob){blob.arrayBuffer().then(x=>{this.result=`data:${blob.type};base64,${Buffer.from(x).toString('base64')}`;this.onloadend?.();});}};
const bytes=await fs.readFile(input);const n=bytes.readUInt32LE(12);const doc=JSON.parse(bytes.subarray(20,20+n));
for(const mat of doc.materials){
  for(const key of Object.keys(mat))if(key.endsWith('Texture'))delete mat[key];
  for(const key of Object.keys(mat.pbrMetallicRoughness??{}))if(key.endsWith('Texture'))delete mat.pbrMetallicRoughness[key];
  delete mat.extensions;
  if(/glass|lens/.test(mat.name??'')){mat.alphaMode='OPAQUE';mat.pbrMetallicRoughness={baseColorFactor:[.025,.045,.055,1],metallicFactor:.2,roughnessFactor:.2};}
}
doc.extensionsRequired=doc.extensionsRequired.filter(x=>x!=='KHR_texture_basisu');doc.extensionsUsed=doc.extensionsUsed.filter(x=>x!=='KHR_texture_basisu');doc.textures=[];doc.images=[];doc.samplers=[];
const json=Buffer.from(JSON.stringify(doc));const padded=(json.length+3)&~3;const header=Buffer.alloc(20+padded,0x20);bytes.copy(header,0,0,20);const binary=bytes.subarray(20+n);header.writeUInt32LE(header.length+binary.length,8);header.writeUInt32LE(padded,12);json.copy(header,20);const buffer=Buffer.concat([header,binary]);
const gltf=await new GLTFLoader().setMeshoptDecoder(MeshoptDecoder).parseAsync(buffer.buffer.slice(buffer.byteOffset,buffer.byteOffset+buffer.byteLength),'');
// Materialize normalized integer/interleaved accessors. This also makes the
// exported file interoperable with numerical GLB readers, not just Three.js.
gltf.scene.traverse(mesh=>{if(!mesh.isMesh)return;for(const [name,attr] of Object.entries(mesh.geometry.attributes)){
  const values=new Float32Array(attr.count*attr.itemSize);for(let i=0;i<attr.count;i++)for(let j=0;j<attr.itemSize;j++)values[i*attr.itemSize+j]=attr.getComponent(i,j);
  mesh.geometry.setAttribute(name,new THREE.BufferAttribute(values,attr.itemSize));
}});
const group=new THREE.Group();group.add(gltf.scene);group.applyMatrix4(new THREE.Matrix4().set(0,0,1,0, 1,0,0,0, 0,1,0,0, 0,0,0,1));group.updateMatrixWorld(true);
const box=new THREE.Box3().setFromObject(group);const center=box.getCenter(new THREE.Vector3());group.position.add(new THREE.Vector3(-center.x,-center.y,-box.min.z));group.updateMatrixWorld(true);
const result=await new GLTFExporter().parseAsync(group,{binary:true,onlyVisible:false});await fs.writeFile(output,Buffer.from(result));
console.log(JSON.stringify({input,output,bytes:result.byteLength,bounds:new THREE.Box3().setFromObject(group)}));
