import {DepthScene} from './depth-scene.js';
const element=id=>document.getElementById(id);
const base='/reconstruction/';
let manifest,scene,playing=false,frameIndex=0,requestId=0,timer=null,camera='front';
const cache=new Map();

function pause(){playing=false;clearTimeout(timer);timer=null;element('play').textContent='Play';}
async function loadFrame(frame){
  const key=frame.depth;
  if(cache.has(key))return cache.get(key);
  const response=await fetch(base+frame.depth);
  if(!response.ok)throw new Error(`Depth request failed (${response.status})`);
  const depth=new Float32Array(await response.arrayBuffer());
  const image=new Image();image.src=base+frame.image;await image.decode();
  const result={depth,image};cache.set(key,result);
  if(cache.size>8)cache.delete(cache.keys().next().value);
  return result;
}
async function showFrame(index){
  const generation=++requestId;
  const settings=manifest.cameras[camera];
  frameIndex=Math.max(0,Math.min(index,settings.frames.length-1));
  const frame=settings.frames[frameIndex];
  element('loading').textContent='Loading frame…';
  try{
    const data=await loadFrame(frame);
    if(generation!==requestId)return false;
    const points=scene.setFrame(data.depth,data.image,frame,settings);
    element('source').src=data.image.src;
    element('timeline').value=frameIndex;
    element('time').textContent=frame.time_seconds.toFixed(1)+' s';
    element('details').textContent=`${points.toLocaleString()} depth points · ${manifest.sample_rate} samples/s · camera-local coordinates`;
    element('loading').textContent='';return true;
  }catch(error){if(generation===requestId){pause();element('loading').textContent=error.message;}return false;}
}
async function advance(){
  if(!playing)return;
  const started=performance.now();
  const next=frameIndex+1;
  if(next>=manifest.cameras[camera].frames.length){pause();return;}
  const shown=await showFrame(next);
  if(playing&&shown){
    const period=1000/manifest.sample_rate/Number(element('speed').value);
    timer=setTimeout(advance,Math.max(0,period-(performance.now()-started)));
  }
}
element('play').addEventListener('click',async()=>{
  if(playing){pause();return;}
  if(frameIndex>=manifest.cameras[camera].frames.length-1)await showFrame(0);
  playing=true;element('play').textContent='Pause';timer=setTimeout(advance,1000/manifest.sample_rate/Number(element('speed').value));
});
element('timeline').addEventListener('input',event=>{pause();showFrame(Number(event.target.value));});
element('previous').addEventListener('click',()=>{pause();showFrame(frameIndex-1);});
element('next').addEventListener('click',()=>{pause();showFrame(frameIndex+1);});
element('camera').addEventListener('change',event=>{pause();camera=event.target.value;cache.clear();scene.reset();showFrame(frameIndex);});
element('reset').addEventListener('click',()=>scene.reset());
element('side').addEventListener('click',()=>scene.side());
element('size').addEventListener('input',event=>scene.size(Number(event.target.value)));
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause();});
window.addEventListener('pagehide',()=>{pause();scene?.dispose();});
async function initialize(){
  const response=await fetch(base+'manifest.json');
  if(!response.ok)throw new Error('Depth preview has not been generated yet.');
  manifest=await response.json();
  if(manifest.status!=='ready')throw new Error('Depth preview is still processing.');
  scene=new DepthScene(element('viewport'));
  element('timeline').max=manifest.cameras[camera].frames.length-1;
  await showFrame(0);
}
initialize().catch(error=>{element('loading').textContent=error.message;});
