import assert from 'node:assert/strict';
import test from 'node:test';
import { RealtimeNavigation } from '../src/realtime-navigation.mjs';

test('the world and commands advance while waiting for a slow observation',async t=>{
  let now=0;
  t.mock.method(performance,'now',()=>now);
  let release;
  const commands=[];
  const engine={ticks:0,status:'running',advanceSteps(action,ticks){
    commands.push({action,ticks});
    this.ticks+=ticks;
  }};
  const live=new RealtimeNavigation(engine,{
    capture:()=>new Promise(resolve=>{ release=resolve; }),
    observe:()=>({time:engine.ticks*.05}),
    onAdvance:()=>{},onClose:()=>{},
  });
  t.after(()=>live.close());
  const first=live.next();
  live.update(.1);
  assert.equal(engine.ticks,2);
  assert.deepEqual(live.act({throttle:.5}),{accepted:true,nextTick:3});
  now=200;
  live.update(.1);
  assert.equal(engine.ticks,4);
  assert.equal(commands.at(-1).action.throttle,.5);
  assert.equal(live.act({throttle:.3,turn:.2}).accepted,true);
  now=450;
  live.update(.1);
  assert.equal(engine.ticks,6);
  assert.deepEqual(commands.at(-1).action,{throttle:.3,turn:.2,brake:false});
  release({key:'first'});
  const frame=await first;
  assert.equal(frame.simTick,2);
  assert.equal(frame.observation.time,.1);
  assert.equal(frame.ageMs,450);
  now=1000;
  live.update(.2);
  assert.deepEqual(commands.at(-1).action,{throttle:.3,turn:.2,brake:false});
});

test('closing realtime control releases waiters and ignores old captures',async()=>{
  let release,closed=0;
  const engine={ticks:0,status:'running'};
  const live=new RealtimeNavigation(engine,{
    capture:()=>new Promise(resolve=>{ release=resolve; }),
    observe:()=>({time:0}),onAdvance:()=>{},onClose:()=>{ closed++; },
  });
  const next=live.next();
  live.update(0);
  live.close();
  release({key:'old'});
  await assert.rejects(next,/已关闭/);
  await assert.rejects(live.next(),/已关闭/);
  assert.equal(closed,1);
  assert.equal(live.latest,undefined);
});

test('a camera failure can be retried without stopping the world or clearing the action',async t=>{
  const applied=[];
  const engine={ticks:0,status:'running',advanceSteps(action,ticks){
    applied.push(action);
    this.ticks+=ticks;
  }};
  let captures=0;
  const live=new RealtimeNavigation(engine,{
    capture:async()=>{
      if (++captures===1) throw new Error('camera unavailable');
      return {key:'recovered'};
    },
    observe:()=>({time:engine.ticks*.05}),onAdvance:()=>{},onClose:()=>{},
  });
  t.after(()=>live.close());
  live.act({throttle:.4});
  const first=live.next();
  live.update(.1);
  await assert.rejects(first,/camera unavailable/);
  assert.equal(engine.ticks,2);
  assert.equal(live.act({throttle:.6}).accepted,true);
  live.update(.1);
  assert.equal(engine.ticks,4);
  assert.equal(captures,1);
  const next=live.next();
  live.update(.1);
  assert.equal((await next).simTick,6);
  assert.equal(applied.at(-1).throttle,.6);
});
