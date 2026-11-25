import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';

/** Camera-local relative-depth diagnostic. No inferred rig transforms are invented. */
export class DepthScene {
  constructor(container) {
    this.container = container;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#080d15');
    this.camera = new THREE.PerspectiveCamera(50,1,0.02,200);
    this.renderer = new THREE.WebGLRenderer({antialias:true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio,2));
    container.append(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera,this.renderer.domElement);
    this.controls.addEventListener('change',()=>this.render());
    this.material = new THREE.PointsMaterial({size:2,sizeAttenuation:false,vertexColors:true});
    this.points = new THREE.Points(new THREE.BufferGeometry(),this.material);
    this.scene.add(this.points);
    this.reset();
    this.resizeObserver = new ResizeObserver(()=>this.resize());
    this.resizeObserver.observe(container);
  }
  resize() {
    const {width,height}=this.container.getBoundingClientRect();
    this.renderer.setSize(width,height);
    this.camera.aspect=width/height;this.camera.updateProjectionMatrix();this.render();
  }
  reset() {
    this.camera.position.set(0,0,0.1);this.controls.target.set(0,0,-8);this.controls.update();this.render();
  }
  side() {
    this.camera.position.set(8,2,-2);this.controls.target.set(0,0,-10);this.controls.update();this.render();
  }
  size(value) { this.material.size=value;this.render(); }
  setFrame(depth,image,frame,settings) {
    const {width,height}=frame;
    if(depth.length!==width*height)throw new Error('Depth dimensions do not match frame');
    const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;
    const context=canvas.getContext('2d',{willReadFrequently:true});
    context.drawImage(image,0,0,width,height);
    const rgb=context.getImageData(0,0,width,height).data;
    const positions=[];const colors=[];
    const [low,high]=settings.inverse_depth_range;
    const focal=settings.projection_focal_pixels;
    const linear=value=>value<=0.04045?value/12.92:((value+0.055)/1.055)**2.4;
    for(let y=0;y<height;y++)for(let x=0;x<width;x++){
      const i=y*width+x;
      if(!Number.isFinite(depth[i]))continue;
      const inverse=Math.max(0,Math.min(1,(depth[i]-low)/Math.max(high-low,1e-6)));
      // Suppress the farthest layer (usually sky); it has no useful observed geometry.
      if(inverse<0.025)continue;
      const z=2/(inverse+0.05);
      positions.push((x-(width-1)/2)*z/focal,-(y-(height-1)/2)*z/focal,-z);
      colors.push(linear(rgb[i*4]/255),linear(rgb[i*4+1]/255),linear(rgb[i*4+2]/255));
    }
    const geometry=new THREE.BufferGeometry();
    geometry.setAttribute('position',new THREE.Float32BufferAttribute(positions,3));
    geometry.setAttribute('color',new THREE.Float32BufferAttribute(colors,3));
    this.points.geometry.dispose();this.points.geometry=geometry;this.render();
    return positions.length/3;
  }
  render(){this.renderer.render(this.scene,this.camera);}
  dispose(){this.resizeObserver.disconnect();this.controls.dispose();this.points.geometry.dispose();this.material.dispose();this.renderer.dispose();}
}
