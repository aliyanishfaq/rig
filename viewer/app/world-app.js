import {WorldScene} from './world-scene.js';
const element=id=>document.getElementById(id);
const base='/world-data/';
let manifest,scene,frameIndex=0,playing=false,timer=null,requestId=0;
const frames=new Map();
const backgroundCache=new Map();
async function fetchPoints(path){const response=await fetch(base+path);if(!response.ok)throw new Error(`Scene data unavailable (${response.status})`);return new Float32Array(await response.arrayBuffer());}
function pause(){playing=false;clearTimeout(timer);timer=null;element('play').textContent='Play';}
function updateSource(){
  const frame=manifest.frames[frameIndex],camera=element('camera').value;
  element('source').src=base+frame.source_images[camera];
  const fit=frame.depth_fits[camera];
  element('view-status').textContent=fit?`Depth fit: ${Math.round(fit.median_withheld_relative_depth_error*100)}% median relative error`:'Depth withheld for this camera at this time; its alignment remains in the shared model.';
  element('source-view').disabled=!frame.camera_poses[camera];
}
async function showFrame(index){
  const generation=++requestId;
  const next=Math.max(0,Math.min(index,manifest.frames.length-1));
  const frame=manifest.frames[next];element('loading').textContent='Loading scene frame…';
  try{
    if(!frames.has(next))frames.set(next,await fetchPoints(frame.cloud));
    if(generation!==requestId)return false;
    frameIndex=next;scene.setFrame(frames.get(next),frame.camera_poses);
    element('timeline').value=next;element('time').textContent=`${frame.time_seconds.toFixed(1)} / ${manifest.duration_seconds.toFixed(1)} s`;
    element('details').textContent=`${Object.keys(frame.depth_fits).length}/6 views contribute depth · ${frame.point_count.toLocaleString()} actor points · 1 sample/s`;
    updateSource();element('loading').textContent='';return true;
  }catch(error){if(generation===requestId){pause();element('loading').textContent=error.message;}return false;}
}
async function advance(){
  if(!playing)return;
  if(frameIndex+1>=manifest.frames.length){pause();return;}
  const start=performance.now();
  if(await showFrame(frameIndex+1)){if(playing)timer=setTimeout(advance,Math.max(0,1000/Number(element('speed').value)-(performance.now()-start)));}
}
async function changeBackground(){
  const kind=element('background').value;
  if(!backgroundCache.has(kind))backgroundCache.set(kind,await fetchPoints(manifest[kind]));
  if(element('background').value===kind)scene.setBackground(backgroundCache.get(kind));
}
async function initialize(){
  const response=await fetch(base+'manifest.json');if(!response.ok)throw new Error('Shared scene has not been exported.');
  manifest=await response.json();scene=new WorldScene(element('viewport'));
  element('timeline').max=manifest.frames.length-1;
  await changeBackground();await showFrame(0);
  for(const control of document.querySelectorAll('button,select,input'))control.disabled=false;
  updateSource();
  element('play').addEventListener('click',async()=>{if(playing){pause();return;}playing=true;element('play').textContent='Pause';if(frameIndex===manifest.frames.length-1&&!await showFrame(0)){pause();return;}if(playing)timer=setTimeout(advance,1000/Number(element('speed').value));});
  element('timeline').addEventListener('input',event=>{pause();showFrame(Number(event.target.value));});
  element('previous').addEventListener('click',()=>{pause();showFrame(frameIndex-1);});
  element('next').addEventListener('click',()=>{pause();showFrame(frameIndex+1);});
  element('camera').addEventListener('change',updateSource);
  element('reset').addEventListener('click',()=>scene.reset());
  element('source-view').addEventListener('click',()=>scene.goToCamera(manifest.frames[frameIndex].camera_poses[element('camera').value]));
  element('size').addEventListener('input',event=>scene.size(Number(event.target.value)));
  element('cameras').addEventListener('change',event=>scene.showCameras(event.target.checked));
  element('background').addEventListener('change',()=>changeBackground().catch(error=>{element('loading').textContent=error.message;}));
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();});
window.addEventListener('pagehide',()=>{pause();scene?.dispose();});
initialize().catch(error=>{element('loading').textContent=error.message;});
