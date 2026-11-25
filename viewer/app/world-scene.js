import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';

const cameraColors = {front:0xa7d4ff,back:0xffcc88,left_pillar:0x9ae7c0,right_pillar:0xf7a7c9,left_repeater:0x9eafff,right_repeater:0xd8bbff};
function pointGeometry(values) {
  if(values.length%6)throw new Error('Invalid point-cloud data');
  const buffer=new THREE.InterleavedBuffer(values,6);
  const geometry=new THREE.BufferGeometry();
  geometry.setAttribute('position',new THREE.InterleavedBufferAttribute(buffer,3,0));
  geometry.setAttribute('color',new THREE.InterleavedBufferAttribute(buffer,3,3));
  return geometry;
}
function cameraOutline(pose) {
  const position=new THREE.Vector3(...pose.position);
  const forward=new THREE.Vector3(...pose.target).sub(position).normalize();
  const up=new THREE.Vector3(...pose.up).normalize();
  const right=new THREE.Vector3().crossVectors(forward,up).normalize();
  const center=position.clone().addScaledVector(forward,.7);
  const corners=[[-1,-1],[1,-1],[1,1],[-1,1]].map(([x,y])=>center.clone().addScaledVector(right,x*.35).addScaledVector(up,y*.23));
  const vertices=[];
  for(let index=0;index<4;index++)vertices.push(position,corners[index],corners[index],corners[(index+1)%4]);
  return new THREE.BufferGeometry().setFromPoints(vertices);
}

export class WorldScene {
  constructor(container) {
    this.container=container;this.scene=new THREE.Scene();this.scene.background=new THREE.Color('#080d15');
    this.camera=new THREE.PerspectiveCamera(50,1,.02,1000);
    this.renderer=new THREE.WebGLRenderer({antialias:true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio,2));container.append(this.renderer.domElement);
    this.controls=new OrbitControls(this.camera,this.renderer.domElement);
    this.controls.addEventListener('change',()=>this.render());
    this.backgroundMaterial=new THREE.PointsMaterial({size:3,sizeAttenuation:false,vertexColors:true});
    this.actorMaterial=new THREE.PointsMaterial({size:5,sizeAttenuation:false,vertexColors:true});
    this.background=new THREE.Points(new THREE.BufferGeometry(),this.backgroundMaterial);
    this.actors=new THREE.Points(new THREE.BufferGeometry(),this.actorMaterial);
    this.markers=new THREE.Group();this.scene.add(this.background,this.actors,this.markers);
    this.reset();this.observer=new ResizeObserver(()=>this.resize());this.observer.observe(container);
  }
  resize(){const {width,height}=this.container.getBoundingClientRect();if(!width||!height)return;this.renderer.setSize(width,height);this.camera.aspect=width/height;this.camera.updateProjectionMatrix();this.render();}
  reset(){this.camera.up.set(0,1,0);this.camera.position.set(18,13,14);this.controls.target.set(0,-1,-12);this.controls.update();this.render();}
  goToCamera(pose){if(!pose)return;this.camera.position.set(...pose.position);this.camera.up.set(...pose.up);this.controls.target.set(...pose.target);this.controls.update();this.render();}
  setBackground(values){this.background.geometry.dispose();this.background.geometry=pointGeometry(values);this.render();}
  setFrame(values,poses){
    this.actors.geometry.dispose();this.actors.geometry=pointGeometry(values);
    for(const marker of [...this.markers.children]){marker.geometry.dispose();marker.material.dispose();this.markers.remove(marker);}
    for(const [name,pose] of Object.entries(poses))this.markers.add(new THREE.LineSegments(cameraOutline(pose),new THREE.LineBasicMaterial({color:cameraColors[name]})));
    this.render();
  }
  size(value){this.backgroundMaterial.size=value;this.actorMaterial.size=value+2;this.render();}
  showCameras(value){this.markers.visible=value;this.render();}
  render(){this.renderer.render(this.scene,this.camera);}
  dispose(){this.observer.disconnect();this.controls.dispose();this.background.geometry.dispose();this.actors.geometry.dispose();this.backgroundMaterial.dispose();this.actorMaterial.dispose();for(const marker of this.markers.children){marker.geometry.dispose();marker.material.dispose();}this.renderer.dispose();}
}
