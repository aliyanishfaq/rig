import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Window} from 'happy-dom';
import {connectReplay,type ReplayState} from '../features/viewer/replay-bridge';

test('published replay controls preserve playback, paused scrubbing, camera and cleanup',()=>{
 const win=new Window();const doc=win.document;
 doc.body.innerHTML='<header>Legacy header</header><main id="viewport"><span id="status" hidden></span></main><footer><button id="play" aria-pressed="true">Pause</button><input id="scrub" type="range" min="0" max="24" value="4"><select id="view"><option value="follow">Follow car</option><option value="orbit">Free camera</option></select><select id="world"><option value="standard">Standard</option><option value="ultra">Ultra</option></select><input id="speed" value="3"><button id="reset">Reset</button></footer>';
 const previous=globalThis.window;
 Object.defineProperty(globalThis,'window',{value:win,configurable:true,writable:true});
 let state:ReplayState|undefined;let pauses=0;win.addEventListener('blur',()=>pauses++);
 const play=doc.querySelector('#play')!;play.addEventListener('click',()=>play.setAttribute('aria-pressed',play.getAttribute('aria-pressed')==='true'?'false':'true'));
 doc.querySelector('#scrub')!.addEventListener('input',()=>play.setAttribute('aria-pressed','false'));
 const frame={contentDocument:doc,contentWindow:win} as unknown as HTMLIFrameElement;
 const bridge=connectReplay(frame,s=>state=s);
 try{
  assert.equal(state?.playing,true);assert.equal(state?.duration,24);
  win.dispatchEvent(new win.Event('blur'));assert.equal(pauses,0);
  bridge.play();assert.equal(state?.playing,false);
  bridge.play();assert.equal(state?.playing,true);
  bridge.seek(12);assert.equal(state?.time,12);assert.equal(state?.playing,false);
  bridge.camera('orbit');assert.equal(state?.camera,'orbit');assert.equal(state?.time,12);
  bridge.world('ultra');assert.equal(state?.world,'ultra');
  bridge.speed('6');assert.equal(state?.speed,'6');
  assert.match(doc.head.textContent!,/display:none/);
 }finally{bridge.dispose();Object.defineProperty(globalThis,'window',{value:previous,configurable:true,writable:true});}
 assert.equal(doc.head.querySelector('style'),null);
 win.dispatchEvent(new win.Event('blur'));assert.equal(pauses,1);
 win.happyDOM.abort();
});
test('failed or incompatible iframe produces a recoverable error',()=>{assert.throws(()=>connectReplay({contentDocument:null,contentWindow:null} as HTMLIFrameElement,()=>{}),/could not load/);});
