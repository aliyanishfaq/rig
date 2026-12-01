import * as THREE from 'three';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {SparkRenderer, SplatMesh} from './vendor/spark.module.js';
import {poseAt} from './replay-sampling.js';
import {observationTime} from './state.js';

// This page renders the exact job assets without the interactive UI or a
// wall-clock animation. The capture driver supplies every simulation time.
const scene = new THREE.Scene();
const renderer = new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:true});
renderer.setPixelRatio(1);
document.body.append(renderer.domElement);
const camera = new THREE.PerspectiveCamera(65,16/9,.08,1000);
camera.up.set(0,0,1);
const spark = new SparkRenderer({renderer,autoUpdate:false,enableLod:false});
scene.add(spark);
let data, actors = [], frameCount=0;
window.__rigCapture = {ready:false,error:null};

async function start(){
  const response=await fetch('./worlds.json');
  if(!response.ok)throw new Error('Replay manifest unavailable');
  data=await response.json();
  scene.background=new THREE.Color(data.background??'#101820');
  const lighting=data.lighting??{};
  const ambient=new THREE.HemisphereLight(lighting.skyColor??'#aab5bf',lighting.groundColor??'#3e3a32',lighting.ambientIntensity??1.2);ambient.position.set(0,0,1);scene.add(ambient);
  const sun=new THREE.DirectionalLight(lighting.sunColor??'#eee7d7',lighting.sunIntensity??1);sun.position.fromArray(lighting.sunPosition??[-20,-15,35]);scene.add(sun);
  const selected=data.worlds.find(w=>w.id===data.defaultWorld)??data.worlds[0];
  const world=new SplatMesh({url:selected.file});await world.initialized;
  if(selected.worldFromAsset)world.applyMatrix4(new THREE.Matrix4().set(...selected.worldFromAsset.flat()));
  scene.add(world);
  for(const track of data.actors){
    const asset=track.kind==='glb'?(await new GLTFLoader().loadAsync(track.file)).scene:new SplatMesh({url:track.file});
    if(asset.initialized)await asset.initialized;
    if(track.assetToLocal)asset.applyMatrix4(new THREE.Matrix4().set(...track.assetToLocal.flat()));
    const local=new THREE.Group();local.rotation.z=track.assetYaw??0;local.add(asset);
    const object=new THREE.Group();object.add(local);scene.add(object);actors.push({track,object});
  }
  const gl=renderer.getContext(), extension=gl.getExtension('WEBGL_debug_renderer_info');
  window.__rigCapture.renderer=extension?gl.getParameter(extension.UNMASKED_RENDERER_WEBGL):gl.getParameter(gl.RENDERER);
  window.__rigCapture.frame=async(time,width,height)=>{
    if(!Number.isFinite(time)||time<0||time>data.duration)throw new Error('Capture time outside replay');
    if(renderer.domElement.width!==width||renderer.domElement.height!==height){
      renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();
    }
    let ego,visibleActors=[];
    for(const {track,object} of actors){
      const pose=poseAt(track,observationTime(track,time,data.duration),track.maxGap??.3);object.visible=Boolean(pose);
      if(pose){object.position.fromArray(pose.position);object.rotation.z=pose.yaw;visibleActors.push({id:track.id,position:pose.position,yaw:pose.yaw});if(track.id===data.egoActor)ego=pose;}
    }
    if(!ego)throw new Error('Recorded Tesla trajectory does not cover capture time');
    // Follow heading on a turning drive, keeping the same body-relative chase.
    const c=Math.cos(ego.yaw),s=Math.sin(ego.yaw),offset=[-7.5,-.25,3.2];
    camera.position.set(ego.position[0]+c*offset[0]-s*offset[1],ego.position[1]+s*offset[0]+c*offset[1],ego.position[2]+offset[2]);
    camera.lookAt(ego.position[0],ego.position[1],ego.position[2]+.72);
    scene.updateMatrixWorld(true);camera.updateMatrixWorld(true);
    // Explicit manual update awaits Spark's depth readback and worker sort.
    // Disable automatic/LOD updates so a frame cannot race a later camera.
    renderer.render(scene,camera);
    await spark.update({scene,camera});
    renderer.render(scene,camera);gl.finish();frameCount++;
    return {time,ego:ego.position,yaw:ego.yaw,camera:camera.position.toArray(),frame:frameCount,visibleActors};
  };
  window.__rigCapture.ready=true;
}
start().catch(e=>{window.__rigCapture.error=String(e.stack??e);console.error(e);});
