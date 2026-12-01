import {test} from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {SWRConfig} from 'swr';
import {DriveDetail} from '../features/drives/drive-detail';
import {status} from '../features/drives/presentation';
import type {Job} from '../features/drives/types';

const base: Job = {
  id:'ready-world',status:'running',created_at:'2026-11-28T00:00:00Z',
  elapsed_seconds:120,current_stage:'render',active_stages:['render'],stages:[],
  options:{duration_seconds:24,offset_seconds:4,quality:'hybrid',recipe:'r9_ultra'},
  artifacts:{replay_url:'http://127.0.0.1:8008/jobs/ready-world/replay/'},
  preview_artifacts:{replay_url:'http://127.0.0.1:8008/jobs/ready-world/preview/replay/',video_url:'http://127.0.0.1:8008/jobs/ready-world/preview/artifacts/video.mp4'},
  final_replay:{ready_at:'2026-11-28T00:02:00Z',interactive_elapsed_seconds:120},
  warnings:[],review:{status:'pending',note:''},
};
function html(job: Job) {
  return renderToStaticMarkup(React.createElement(SWRConfig,
    {value:{provider:()=>new Map(),fallback:{['/jobs/'+job.id]:job}}},
    React.createElement(DriveDetail,{id:job.id})));
}
test('actual detail selects refined interactive world while movie is unfinished',()=>{
  const page=html(base);
  assert.match(page,/Your world is ready/);
  assert.match(page,/Explore your refined world while we render its video/);
  assert.match(page,/World ready · Rendering video/);
  assert.match(page,/src="\/api\/pipeline\/jobs\/ready-world\/replay\/"/);
  assert.doesNotMatch(page,/preview\/replay\/|<video|Save video|Reconstruction complete/);
});
test('failed movie keeps world accessible and displays resume instead of completion',()=>{
  const job={...base,status:'failed' as const,error:{message:'Encoder interrupted'}};
  const page=html(job);
  assert.match(page,/Your refined world is available/);
  assert.match(page,/Resume processing/);
  assert.match(page,/Encoder interrupted/);
  assert.equal(status(job),'Needs attention');
  assert.doesNotMatch(page,/Save video|Reconstruction complete|World ready · Rendering video/);
});
test('legacy draft and completed records retain their existing display',()=>{
  const {final_replay:_,...old}=base;
  const draft=html({...old,artifacts:{}});
  assert.match(draft,/Preview ready/);assert.match(draft,/Draft preview/);
  const complete=html({...old,status:'succeeded',artifacts:{...base.artifacts,video_url:'http://127.0.0.1:8008/jobs/ready-world/artifacts/video.mp4'}});
  assert.match(complete,/Reconstruction complete/);assert.match(complete,/Save video/);
});
