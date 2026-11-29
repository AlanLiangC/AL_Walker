import assert from 'node:assert/strict';
import { presentationEngine,presentationState } from '../../src/presentation.mjs';
import { PhotoView } from '../../src/photo-view.mjs';
import { CityEngine } from '../../src/engine.mjs';
import { visualState } from '../../src/visual-state.mjs';

const engine={ticks:3,time:.15,player:{x:1,z:0,yaw:-Math.PI+.1,speed:2},
  actors:[{id:'walker',x:1,z:1,yaw:0,progress:.1}]};
const previous={tick:2,player:{x:.9,z:0,yaw:Math.PI-.1,speed:1},
  actors:[{id:'walker',x:.9,z:1,yaw:0,progress:0}]};
const original=JSON.stringify(engine);
const display=presentationEngine(engine,previous,.5);
assert.equal(display.player.x,.95);
assert.ok(Math.abs(Math.abs(display.player.yaw)-Math.PI)<1e-12);
assert.equal(display.actors[0].progress,.05);
assert.ok(Math.abs(display.presentationTime-.125)<1e-12);
assert.equal(JSON.stringify(engine),original);
assert.equal(presentationEngine(engine,{...previous,tick:0},.5),engine);
assert.equal(presentationEngine(engine,{...previous,player:{...previous.player,x:20}},.5).player.x,1);
const snapshot=presentationState(engine);
snapshot.player.x=10;
assert.equal(engine.player.x,1);

// Rendering interpolated states must not alter rules, traffic, measurements or
// the result of replaying the same actions in an engine without a preview.
const live=new CityEngine({episodeId:'boulevard-01-e02'});
const control=new CityEngine({episodeId:'boulevard-01-e02'});
for (let i=0;i<100;i++) {
  const before=presentationState(live),action={throttle:.4,turn:Math.sin(i*.1)*.2};
  live.step(action);control.step(action);
  for (const alpha of [0,.33,.67,1]) {
    visualState(presentationEngine(live,before,alpha),
      {eye:[0,1,0],target:[0,1,-1],fov:70,far:160});
  }
}
assert.deepEqual(live.snapshot(),control.snapshot());

const bitmaps=[];
globalThis.createImageBitmap=async()=>{
  const image={closed:false,close(){this.closed=true;}};
  bitmaps.push(image);
  return image;
};
const drawn=[];
const photo=new PhotoView(()=>{},(_image,frame)=>drawn.push(frame.key));
const state={ticks:5};
let release;
photo.capture(state,()=>new Promise(resolve=>{release=resolve;}));
state.ticks=6;
release({key:'stale-step',tick:5,image:{}});
await photo.pending;
assert.deepEqual(drawn,[]);
assert.ok(bitmaps.at(-1).closed);

photo.capture(state,async()=>({key:'exact-step',tick:6,image:{}}));
await photo.pending;
assert.deepEqual(drawn,['exact-step']);
photo.invalidate();
photo.capture(state,()=>new Promise(resolve=>{release=resolve;}));
photo.invalidate();
release({key:'old-revision',tick:6,image:{}});
await photo.pending;
assert.deepEqual(drawn,['exact-step']);

const capture=async(key,tick,capturedAt,now)=>{
  photo.capture(state,async()=>({key,tick,capturedAt,image:{}}),{realtime:true,now});
  await photo.pending;
};
await capture('first',5,10,100);
photo.present(state,100);
assert.equal(drawn.length,1); // Prime a small jitter buffer before starting.
await capture('second',6,20,134);
photo.present(state,134);
assert.equal(drawn.at(-1),'first');
photo.present(state,145);
assert.equal(drawn.at(-1),'first');
photo.present(state,168);
assert.equal(drawn.at(-1),'second');
await capture('late',5,5,168);
assert.equal(photo.queue.length,0);
await capture('future',7,30,202);
assert.equal(photo.queue.length,0);
await capture('queued',6,40,236);
photo.invalidate();
assert.equal(photo.queue.length,0);
assert.ok(bitmaps.every(image=>image.closed));
const ordered=[];
const buffered=new PhotoView(()=>{},(_image,frame)=>ordered.push(frame.key));
const moving={ticks:20};
buffered.capture(moving,async()=>({key:'ready',tick:20,image:{}}));
await buffered.pending;
let releaseA,releaseB;
buffered.capture(moving,()=>new Promise(resolve=>{releaseA=resolve;}),{realtime:true,now:100});
buffered.capture(moving,()=>new Promise(resolve=>{releaseB=resolve;}),{realtime:true,now:134});
releaseB({key:'B',tick:20,capturedAt:134,image:{}});
releaseA({key:'A',tick:19,capturedAt:100,image:{}});
await buffered.pending;
buffered.present(moving,200);buffered.present(moving,234);
assert.deepEqual(ordered,['ready','A','B']);
assert.ok(bitmaps.every(image=>image.closed));
console.log('Interpolation, exact-step capture, revision changes, pacing and stale/future frame rejection passed.');
