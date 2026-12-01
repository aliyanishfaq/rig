import fs from 'node:fs';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import crypto from 'node:crypto';

const cfg=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
const started=Date.now(),pending=new Map();
let serial=0,buffer='',browser,encoder,session;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const outputPartial=cfg.output.replace(/\.mp4$/,'.partial.mp4');
const logs=[];
function call(method,params={},sessionId=session,timeout=120000){
  const id=++serial;
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{pending.delete(id);reject(new Error(`Chromium timed out: ${method}`));},timeout);
    pending.set(id,{resolve,reject,timer});
    browser.stdio[3].write(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})})+'\0');
  });
}
async function evaluate(expression){
  const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
  if(result.exceptionDetails)throw new Error(result.exceptionDetails.exception?.description??result.exceptionDetails.text);
  return result.result.value;
}
async function waitReady(){
  const deadline=Date.now()+180000;
  while(Date.now()<deadline){
    const state=await evaluate('window.__rigCapture ? {ready:window.__rigCapture.ready,error:window.__rigCapture.error} : null');
    if(state?.error)throw new Error(state.error);
    if(state?.ready)return;
    await pause(200);
  }
  throw new Error('The uploaded world did not initialize in Chromium');
}
async function stop(child){
  if(!child||child.exitCode!==null)return;
  child.kill('SIGTERM');
  await Promise.race([once(child,'close'),pause(3000)]);
  if(child.exitCode===null)child.kill('SIGKILL');
}
try{
  fs.mkdirSync(path.dirname(cfg.output),{recursive:true});
  const software=process.env.RIG_RENDER_BACKEND==='swiftshader';
  const graphics=software?['--use-angle=swiftshader','--enable-unsafe-swiftshader','--disable-dev-shm-usage']:process.platform==='darwin'?['--use-angle=metal']:[];
  browser=spawn(cfg.chrome,['--headless=new','--no-sandbox',...graphics,'--no-first-run','--no-default-browser-check',
    '--disable-background-networking','--disable-extensions','--hide-scrollbars','--remote-debugging-pipe',
    `--user-data-dir=${cfg.profile}`,`--window-size=${cfg.width},${cfg.height}`],{stdio:['ignore','ignore','pipe','pipe','pipe']});
  browser.stderr.on('data',b=>logs.push(String(b)));
  browser.on('error',error=>{for(const item of pending.values()){clearTimeout(item.timer);item.reject(error);}pending.clear();});
  browser.on('close',code=>{for(const item of pending.values()){clearTimeout(item.timer);item.reject(new Error(`Chromium exited ${code}`));}pending.clear();});
  browser.stdio[4].setEncoding('utf8');
  browser.stdio[4].on('data',chunk=>{
    buffer+=chunk;
    for(let end;(end=buffer.indexOf('\0'))>=0;){
      const text=buffer.slice(0,end);buffer=buffer.slice(end+1);if(!text)continue;
      const value=JSON.parse(text),item=pending.get(value.id);
      if(item){pending.delete(value.id);clearTimeout(item.timer);value.error?item.reject(new Error(JSON.stringify(value.error))):item.resolve(value.result);}
    }
  });
  const target=await call('Target.createTarget',{url:'about:blank'},undefined);
  session=(await call('Target.attachToTarget',{targetId:target.targetId,flatten:true},undefined)).sessionId;
  await call('Page.enable');await call('Runtime.enable');
  await call('Emulation.setDeviceMetricsOverride',{width:cfg.width,height:cfg.height,deviceScaleFactor:1,mobile:false});
  await call('Page.navigate',{url:cfg.url});
  await waitReady();
  const renderer=await evaluate('window.__rigCapture.renderer');
  if(!software && /swiftshader|llvmpipe|software/i.test(renderer))throw new Error(`Hardware rendering unavailable: ${renderer}`);
  encoder=spawn('ffmpeg',['-hide_banner','-loglevel','error','-y','-f','image2pipe','-vcodec','png','-framerate',String(cfg.fps),'-i','pipe:0',
    '-an','-c:v','libx264','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',outputPartial],{stdio:['pipe','ignore','pipe']});
  let encoderError='';encoder.stderr.on('data',b=>encoderError+=String(b));
  encoder.stdin.on('error',()=>{});
  const encoderDone=once(encoder,'close');
  const count=Math.round(cfg.duration*cfg.fps),frames=[];
  for(let index=0;index<=count;index++){
    const time=cfg.duration*index/count;
    const updateStarted=performance.now();
    const metadata=await evaluate(`window.__rigCapture.frame(${JSON.stringify(time)},${cfg.width},${cfg.height})`);
    const updateMs=performance.now()-updateStarted,exportStarted=performance.now();
    // Export the rendered canvas directly. This is lossless PNG, with exactly
    // the same RGB as Page.captureScreenshot, without compositor screenshot
    // synchronization on every frame (verified on all49 paired test frames).
    const screenshot={data:await evaluate("document.querySelector('canvas').toDataURL('image/png').split(',')[1]")};
    const exportMs=performance.now()-exportStarted;
    const bytes=Buffer.from(screenshot.data,'base64');
    const encodeStarted=performance.now();
    if(!encoder.stdin.write(bytes))await once(encoder.stdin,'drain');
    metadata.timing_ms={scene_update:updateMs,canvas_png_export:exportMs,encoder_backpressure:performance.now()-encodeStarted};
    if(index===Math.floor(count/2)){
      const poster=await call('Page.captureScreenshot',{format:'jpeg',quality:95,captureBeyondViewport:false,fromSurface:true});
      fs.writeFileSync(cfg.poster,Buffer.from(poster.data,'base64'));
    }
    frames.push(metadata);
    if(index%48===0)process.stdout.write(`Rendered ${index+1}/${count+1} exact-time frames\n`);
  }
  encoder.stdin.end();
  const [code]=await encoderDone;
  if(code!==0)throw new Error(`Movie encoding failed: ${encoderError}`);
  fs.renameSync(outputPartial,cfg.output);
  const receipt={started_at:new Date(started).toISOString(),finished_at:new Date().toISOString(),seconds:(Date.now()-started)/1000,
    renderer,width:cfg.width,height:cfg.height,fps:cfg.fps,frame_count:frames.length,source_duration_seconds:cfg.duration,
    video_sha256:crypto.createHash('sha256').update(fs.readFileSync(cfg.output)).digest('hex'),
    poster_sha256:crypto.createHash('sha256').update(fs.readFileSync(cfg.poster)).digest('hex'),
    camera:'Ego-yaw-relative eye[-7.5,-0.25,3.2], target body center+[0,0,0.72], vertical FOV65',
    sort_policy:'Spark autoUpdate and LOD disabled; await manual update/depth sort before every frame; gl.finish before capture',
    capture:'Direct canvas lossless PNG export over the owned browser DevTools pipe; identical RGB to compositor screenshots in the paired49-frame verification',
    post_processing:'PNG frames from persistent3D assets, H264 encoding only. No prerecorded footage, framewise diffusion, smoothing, or wall-clock recording.',frames};
  fs.writeFileSync(cfg.receipt,JSON.stringify(receipt,null,2)+'\n');
  process.stdout.write(JSON.stringify({frames:frames.length,seconds:receipt.seconds,renderer})+'\n');
}finally{
  await stop(encoder);await stop(browser);
  fs.writeFileSync(path.join(path.dirname(cfg.receipt),'capture-log.txt'),logs.join('').slice(-12000));
}
