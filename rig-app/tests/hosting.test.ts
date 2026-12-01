import {test} from 'node:test';
import assert from 'node:assert/strict';
import {proxy} from '../lib/pipeline-proxy';
import {pipelineOrigin} from '../lib/pipeline-origin';
import {artifact} from '../features/drives/api';
import {recipe} from '../features/drives/presentation';
import type {Job} from '../features/drives/types';

function hosted(t: {after: (fn:()=>void)=>void}) {
  const keys=['RIG_AUTH_MODE','RIG_SITE_URL','RIG_API_URL'];
  const saved=keys.map(k=>process.env[k]);
  process.env.RIG_AUTH_MODE='email';process.env.RIG_SITE_URL='https://rig.example';
  process.env.RIG_API_URL='https://pipeline.fly.dev';
  t.after(()=>keys.forEach((k,i)=>{if(saved[i]===undefined)delete process.env[k];else process.env[k]=saved[i];}));
}
test('hosted gateway returns a no-store direct upload target only to an authenticated same-origin caller',async t=>{
 hosted(t);
 t.mock.method(globalThis,'fetch',async()=>Response.json({auth_mode:'email'}));
 const request=()=>new Request('https://rig.example/api/pipeline/upload-target', {method:'POST',headers:{origin:'https://rig.example'}});
 assert.equal((await proxy(request(),['upload-target'])).status,401);
 const response=await proxy(request(),['upload-target'],'user-session');
 assert.equal(response.headers.get('cache-control'),'private, no-store');
 assert.deepEqual(await response.json(),{url:'https://pipeline.fly.dev/jobs',authorization:'Bearer user-session'});
 const foreign=new Request('https://rig.example/api/pipeline/upload-target',{method:'POST',headers:{origin:'https://evil.example'}});
 assert.equal((await proxy(foreign,['upload-target'],'user-session')).status,403);
 assert.equal((await proxy(request(),['jobs'],'user-session')).status,413);
});
test('control requests reach only the configured Fly origin with the verified user token',async t=>{
 hosted(t);
 t.mock.method(globalThis,'fetch',async (url:string, init?:RequestInit)=>{
  if(url.endsWith('/health/live'))return Response.json({auth_mode:'email'});
  assert.equal(url,'https://pipeline.fly.dev/jobs');
  assert.equal(new Headers(init?.headers).get('authorization'),'Bearer user-session');
  return Response.json({jobs:[]});
 });
 const response=await proxy(new Request('https://rig.example/api/pipeline/jobs'),['jobs'],'user-session');
 assert.equal(response.status,200);
 for(const bad of ['http://pipeline.fly.dev','https://user:password@pipeline.fly.dev','https://pipeline.fly.dev/path']){
  process.env.RIG_API_URL=bad;assert.throws(()=>pipelineOrigin());
 }
 process.env.RIG_API_URL='https://pipeline.fly.dev';process.env.RIG_AUTH_MODE='local';assert.throws(()=>pipelineOrigin());
});
test('private assets use the same-origin external rewrite and legacy recipe records display clean names',()=>{
 assert.equal(artifact('https://pipeline.fly.dev/access/ticket/jobs/id/replay/'),'/media/access/ticket/jobs/id/replay/');
 for(const id of ['ultra','r9_ultra'])assert.equal(recipe({options:{recipe:id}} as Job),'Ultra');
 for(const id of ['standard','r9_standard'])assert.equal(recipe({options:{recipe:id}} as Job),'Standard');
});
