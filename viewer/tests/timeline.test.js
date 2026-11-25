import test from 'node:test';
import assert from 'node:assert/strict';
import {buildTracks, clipAt} from '../app/timeline.js';
test('different camera start times share a clock and preserve missing footage',()=>{
  const event={start_utc:'2026-11-24T00:00:00Z',segments:[{id:'a',camera_clip_ids:{front:1,back:2}}]};
  const clips={1:{capture_start_utc:'2026-11-24T00:00:00Z',duration_seconds:60},2:{capture_start_utc:'2026-11-24T00:00:01Z',duration_seconds:58}};
  const tracks=buildTracks(event,clips);
  assert.equal(clipAt(tracks.back,0.5),null);
  assert.equal(clipAt(tracks.back,10).start,1);
  assert.equal(clipAt(tracks.back,59),null);
  assert.equal(clipAt(tracks.front,59).end,60);
  assert.equal(clipAt(tracks.left_pillar,10),null);
});
test('clip boundaries prefer the newer overlapping clip and retain real gaps',()=>{
  const track=[{id:1,start:0,end:60.2},{id:2,start:60,end:119},{id:3,start:121,end:180}];
  assert.equal(clipAt(track,60).id,2);
  assert.equal(clipAt(track,120),null);
  assert.equal(clipAt(track,121).id,3);
  assert.equal(clipAt(track,180),null);
});
