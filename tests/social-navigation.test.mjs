import assert from 'node:assert/strict';
import test from 'node:test';
import { CityEngine } from '../src/engine.mjs';
import { socialCatalog } from '../src/scene-families.mjs';
import { socialTraffic } from '../src/social-navigation.mjs';
import { SocialMetrics } from '../src/social-metrics.mjs';
import {urbanTraffic} from '../src/urban-traffic.mjs';
import { encounterMinimum, nativeSocialScenarios, socialScenarios } from '../src/social-scenarios.mjs';

const empty={bounds:{x1:-10,x2:10,z1:-10,z2:10},colliders:[],crossings:[],roads:[],surfaceAt:()=>0};
const person={id:'a',kind:'pedestrian',color:'#83958a',x:-3,z:0,y:0,yaw:Math.PI/2,speed:0,progress:0};
function encounter(robot) {
  const base={createTraffic:()=>[{...person}],advanceTraffic:actors=>actors.map(a=>({...a}))};
  const traffic=socialTraffic(base,empty,1,null,new Map([['a',{
    points:[[-3,0],[3,0]],speed:1.2,temperament:'attentive',
  }]]));
  let actors=traffic.createTraffic(),minimum=Infinity,lateral=0,farthest=-3;
  for(let i=0;i<160;i++) {
    actors=traffic.advanceTraffic(actors,robot,(i+1)*.05,.05,{wet:0,robotRadius:.35});
    const p=actors[0];
    minimum=Math.min(minimum,Math.hypot(p.x-robot.x,p.z-robot.z));
    lateral=Math.max(lateral,Math.abs(p.z));farthest=Math.max(farthest,p.x);
  }
  return {minimum,lateral,farthest};
}

test('pedestrian steers around a robot with physical separation and makes progress',()=>{
  const result=encounter({x:0,z:.15,yaw:0,speed:0});
  assert.ok(result.minimum>=.29+.35+.025-1e-8,JSON.stringify(result));
  assert.ok(result.lateral>.35,JSON.stringify(result));
  assert.ok(result.farthest>2,JSON.stringify(result));
  const absent=encounter({x:100,z:100,yaw:0,speed:0});
  assert.ok(absent.lateral<1e-8);
});

test('same action sequence and reset seed reproduce interactive crowd states',()=>{
  const config={episodeId:'transit-07-s04',seed:1729};
  const a=new CityEngine(config),b=new CityEngine(config);
  for(let i=0;i<120;i++) {
    const action={throttle:i<60?.24:0,turn:i%11<5?.03:-.03};
    a.step(action,1);b.step(action,1);
  }
  assert.deepEqual(a.snapshot(),b.snapshot());
  const first=new CityEngine(config).snapshot();
  a.reset(config);assert.deepEqual(a.snapshot(),first);
});

test('policy observations exclude social ground truth and diagnostic metrics',()=>{
  const e=new CityEngine({episodeId:'market-09-s04'});
  e.step({throttle:0},10);
  const policy=e.observePolicy();
  assert.deepEqual(Object.keys(policy).sort(),['mission','sensors','status','time']);
  assert.ok(!JSON.stringify(policy).includes('preferredSpeed'));
  assert.ok(!JSON.stringify(policy).includes('groupId'));
  assert.ok(e.snapshot().social);
});

test('group and personal-space evaluation counts duration and resets',()=>{
  const metrics=new SocialMetrics(.35);
  const humans=[-1,1].map((x,i)=>({...person,id:'group-'+i,x,z:0,
    social:{groupId:1,vx:0,vz:0,preferredSpeed:1}}));
  const robot={x:0,z:0,speed:0};
  for(let i=0;i<20;i++)metrics.update(robot,robot,humans,.05,new Set());
  assert.equal(metrics.snapshot().groupSpaceSeconds,1);
  assert.equal(metrics.snapshot().groupIntrusions,1);
  assert.equal(new SocialMetrics(.35).snapshot().groupIntrusions,0);
});

test('published social tasks have the required participants and crossing modes',()=>{
  const kinds=new Set(),bySplit=new Map();
  for(const ep of socialCatalog) {
    const e=new CityEngine({episodeId:ep.id}),encounter=e.world.socialEncounter;
    assert.equal(encounter.status,'placed',ep.id);
    const scenario=[...socialScenarios,...nativeSocialScenarios].find(s=>s.id===ep.scenario);
    assert.ok(encounter.participants>=encounterMinimum(scenario),ep.id);
    if(['signal','yield'].includes(encounter.kind))assert.ok(e.task.points.length&&
      e.world.layout.routes[e.world.episode.routeIndex].crossings.some(id=>
        e.world.crossings.find(c=>c.id===id).mode===encounter.kind),ep.id);
    kinds.add(encounter.kind);
    if(!bySplit.has(ep.split))bySplit.set(ep.split,new Set());
    bySplit.get(ep.split).add(encounter.kind);
  }
  assert.equal(kinds.size,socialScenarios.length+nativeSocialScenarios.length);
  for(const split of ['train','validation','test']) {
    for(const {encounter} of socialScenarios)assert.ok(bySplit.get(split)?.has(encounter),split+' '+encounter);
  }
});

test('native vehicles on different routes queue behind a stopped physical leader',()=>{
  const loop=[[0,0,0],[100,0,0],[100,20,0],[0,20,0],[0,0,0]];
  const layout={...empty,native:{drivingRoutes:[loop,loop],walkingRoutes:[]}};
  const traffic=urbanTraffic(layout,{}, {density:1},1,0,{points:[[0,0],[20,0]]});
  let actors=traffic.createTraffic();
  actors[0]={...actors[0],x:0,z:0,progress:0,speed:4,yaw:Math.PI/2};
  const stopped={...actors[1],x:5,z:0,progress:5,speed:0,yaw:Math.PI/2};
  actors[1]=stopped;
  for(let i=0;i<120;i++) {
    actors=traffic.advanceTraffic(actors,{x:1000,z:1000},i*.05,.05,{wet:0});
    assert.ok(stopped.x-actors[0].x>=4.55-1e-6);
    actors[1]=stopped;
  }
  assert.ok(actors[0].speed<.01);
});
