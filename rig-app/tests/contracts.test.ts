import {test} from 'node:test';
import assert from 'node:assert/strict';
import {proxy} from '../lib/pipeline-proxy';
import {cameraForFilename,fileError} from '../features/drives/files';
import {artifact} from '../features/drives/api';
test('Tesla names identify six separate camera roles',()=>{
 for(const role of ['front','back','left_pillar','right_pillar','left_repeater','right_repeater']) assert.equal(cameraForFilename(`2026-11-26_02-40-00-${role}.mp4`),role);
 assert.equal(cameraForFilename('rear.mp4'),'back');assert.equal(cameraForFilename('unknown.mp4'),undefined);
 assert.equal(fileError({name:'front.mp4',size:1024}),undefined);assert.ok(fileError({name:'front.mp4',size:0}));assert.ok(fileError({name:'front.mov',size:20}));assert.ok(fileError({name:'front.mp4',size:1024**3+1}));
});
test('artifacts resolve to local proxy',()=>{assert.equal(artifact('http://127.0.0.1:8008/jobs/abc/replay/'),'/api/pipeline/jobs/abc/replay/');assert.equal(artifact('https://example.com/secrets'),undefined);});
test('foreign and missing origins cannot write',async()=>{
 for(const origin of ['https://foreign.example',undefined]){assert.equal((await proxy(new Request('http://localhost:3000/api/pipeline/jobs',{method:'POST',headers:origin?{origin}:{}}),['jobs'])).status,403);}
});
test('six-file upload streams the personal key without putting it in headers or URLs',async(t)=>{
 const body=new FormData(); for(const role of ['front','back','left_pillar','right_pillar','left_repeater','right_repeater'])body.append(role,new Blob([role]),`${role}.mp4`);
 body.append('worldlabs_api_key','test-personal-key');
 t.mock.method(globalThis,'fetch',async(url:string,init:RequestInit)=>{assert.equal(url,'http://127.0.0.1:8008/jobs');const h=new Headers(init.headers);assert.equal(h.get('origin'),'http://127.0.0.1:8008');assert.equal(h.get('idempotency-key'),'safe-retry-key');const parsed=await new Response(init.body,{headers:h}).formData();assert.equal([...parsed.keys()].length,7);assert.equal(parsed.get('worldlabs_api_key'),'test-personal-key');assert.ok(!JSON.stringify([...h.entries()]).includes('test-personal-key'));return Response.json({id:'job-1'},{status:202});});
 assert.equal((await proxy(new Request('http://localhost:3000/api/pipeline/jobs',{method:'POST',headers:{origin:'http://localhost:3000','idempotency-key':'safe-retry-key'},body}),['jobs'])).status,202);
});
test('byte ranges survive proxy for video seeking',async(t)=>{
 t.mock.method(globalThis,'fetch',async(_url:string,init:RequestInit)=>{assert.equal(new Headers(init.headers).get('range'),'bytes=0-3');return new Response('test',{status:206,headers:{'content-range':'bytes 0-3/100','accept-ranges':'bytes'}});});
 const response=await proxy(new Request('http://localhost:3000/api/pipeline/jobs/a/artifacts/video.mp4',{headers:{range:'bytes=0-3'}}),['jobs','a','artifacts','video.mp4']);assert.equal(response.status,206);assert.equal(response.headers.get('content-range'),'bytes 0-3/100');assert.equal(await response.text(),'test');
});
test('unpublished paths are rejected',async()=>{assert.equal((await proxy(new Request('http://localhost:3000/api/pipeline/secrets'),['secrets'])).status,404);assert.equal((await proxy(new Request('http://localhost:3000/api/pipeline/jobs'),['jobs','..'])).status,404);});

test('Next normalized URL accepts the actual loopback Host but blocks DNS rebinding',async(t)=>{
 t.mock.method(globalThis,'fetch',async()=>Response.json({ok:true}));
 const req=new Request('http://localhost:3000/api/pipeline/jobs',{method:'POST',headers:{host:'127.0.0.1:3000',origin:'http://127.0.0.1:3000'}});
 assert.equal((await proxy(req,['jobs'])).status,200);
 const rebound=new Request('http://localhost:3000/api/pipeline/jobs',{method:'POST',headers:{host:'evil.example:3000',origin:'http://evil.example:3000'}});
 assert.equal((await proxy(rebound,['jobs'])).status,403);
});
test('Google gateway refuses a legacy API and forwards only server session credentials',async(t)=>{
 const oldMode=process.env.RIG_AUTH_MODE,oldSite=process.env.RIG_SITE_URL;
 process.env.RIG_AUTH_MODE='google';process.env.RIG_SITE_URL='https://rig.example';
 t.after(()=>{if(oldMode===undefined)delete process.env.RIG_AUTH_MODE;else process.env.RIG_AUTH_MODE=oldMode;if(oldSite===undefined)delete process.env.RIG_SITE_URL;else process.env.RIG_SITE_URL=oldSite;});
 let mode='local',calls=0;
 t.mock.method(globalThis,'fetch',async(url:string,init:RequestInit)=>{
  if(url.endsWith('/health/live'))return Response.json({auth_mode:mode});
  calls++;const h=new Headers(init.headers);assert.equal(h.get('authorization'),'Bearer server-session');assert.equal(h.get('x-user-id'),null);return Response.json({jobs:[]});
 });
 const request=()=>new Request('http://localhost:3000/api/pipeline/jobs',{headers:{host:'rig.example',authorization:'Bearer forged','x-user-id':'someone-else'}});
 assert.equal((await proxy(request(),['jobs'])).status,401);
 assert.equal((await proxy(request(),['jobs'],'server-session')).status,503);assert.equal(calls,0);
 mode='google';assert.equal((await proxy(request(),['jobs'],'server-session')).status,200);assert.equal(calls,1);
});

test('email mode exposes public Explore without forwarding private credentials',async(t)=>{
 const oldMode=process.env.RIG_AUTH_MODE,oldSite=process.env.RIG_SITE_URL;
 process.env.RIG_AUTH_MODE='email';process.env.RIG_SITE_URL='https://rig.example';
 t.after(()=>{if(oldMode===undefined)delete process.env.RIG_AUTH_MODE;else process.env.RIG_AUTH_MODE=oldMode;if(oldSite===undefined)delete process.env.RIG_SITE_URL;else process.env.RIG_SITE_URL=oldSite;});
 let calls=0;
 t.mock.method(globalThis,'fetch',async(url:string,init:RequestInit)=>{
  calls++;assert.equal(url,'http://127.0.0.1:8008/explore?offset=24');
  assert.equal(new Headers(init.headers).get('authorization'),null);
  return Response.json({worlds:[],next_offset:null});
 });
 const response=await proxy(new Request('https://rig.example/api/pipeline/explore?offset=24',{headers:{authorization:'Bearer untrusted'}}),['explore'],'private-session');
 assert.equal(response.status,200);assert.equal(response.headers.get('cache-control'),'no-store');
 assert.equal((await proxy(new Request('https://rig.example/api/pipeline/jobs'),['jobs'])).status,401);
 assert.equal((await proxy(new Request('https://rig.example/api/pipeline/explore',{method:'POST',headers:{origin:'https://rig.example'}}),['explore'])).status,404);
 assert.equal(calls,1);
});
