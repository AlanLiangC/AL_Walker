import assert from 'node:assert/strict';
import test from 'node:test';
import { CityEngine } from '../src/engine.mjs';
import { contains, distance } from '../src/math.mjs';
import { makeRoute } from '../src/navigation.mjs';
import { challengeCatalog, episodeCatalog, nativeDistricts, nativeExtendedRoutes, socialCatalog } from '../src/scene-families.mjs';
import { getUrbanScene } from '../src/urban-scene.mjs';

test('district routes fit a Go2 and cross roads only at their declared crossings',()=>{
  for(const id of nativeDistricts.keys()) {
    const layout=getUrbanScene(id);
    assert.equal(layout.routes.length,20,id);
    for(const [i,route] of layout.routes.entries()) {
      const crossings=new Set();
      let height;
      for(let k=1;k<route.points.length;k++) {
        const a=route.points[k-1],b=route.points[k];
        const samples=Math.max(1,Math.ceil(distance(a,b)/.15));
        for(let j=0;j<=samples;j++) {
          const p=a.map((v,axis)=>v+(b[axis]-v)*j/samples);
          assert.ok(layout.traversable(...p,.46),id+' '+i+' '+p);
          if(layout.native.streetElevationCap!==undefined) {
            assert.ok(layout.surfaceAt(...p)<=layout.native.streetElevationCap,id+' '+i+' off street level');
          }
          if(layout.native.routeHeightStep!==undefined) {
            const next=layout.surfaceAt(...p);
            if(height!==undefined)assert.ok(Math.abs(next-height)<=layout.native.routeHeightStep,id+' '+i+' altitude jump');
            height=next;
          }
          for(const crossing of layout.crossings)if(contains(crossing,...p))crossings.add(crossing.id);
          assert.ok(!layout.roadAt(...p)||layout.crossings.some(c=>contains(c,...p)),id+' '+i+' '+p);
        }
      }
      assert.deepEqual([...crossings].sort(),[...route.crossings].sort(),id+' '+i);
    }
  }
});

test('native tasks initialize and advance with their scene, actors and rules',()=>{
  const episodes=[...episodeCatalog,...challengeCatalog,...socialCatalog].filter(ep=>ep.sceneId.startsWith('native-'));
  for(const episode of episodes) {
    const sim=new CityEngine({episodeId:episode.id});
    assert.equal(sim.world.layout.id,episode.sceneId,episode.id);
    assert.equal(sim.task.id,episode.id);
    if(episode.scenario==='gridlock') {
      assert.equal(sim.actors.filter(a=>a.id.includes('-queue-')).length,5,episode.id);
    }
    sim.step({throttle:0,turn:0},12);
    assert.equal(sim.ticks,12,episode.id);
  }
});

test('extended native routes have valid Go2 corridors, marked crossings and spaced checkpoints',()=>{
  assert.equal(nativeExtendedRoutes.size,7);
  for (const [id,missions] of nativeExtendedRoutes) {
    const layout=getUrbanScene(id);
    assert.equal(missions.length,8,id);
    const pairs=missions.map(r=>[r.start,r.goal].sort((a,b)=>a-b).join(':'));
    assert.equal(new Set(pairs).size,missions.length,id);
    for (const mission of missions) {
      const route=makeRoute(mission.points);
      assert.ok(route.total>=80&&route.turns.length>=3,id);
      assert.equal(route.turns.length,mission.turns,id);
      assert.ok(mission.checkpoints.length>=2,id);
      const crossings=new Set();
      let previousHeight, previousAlong=0;
      for (const {from,to,length} of route.segments) {
        const samples=Math.ceil(length/.04);
        for (let i=0;i<=samples;i++) {
          const p=from.map((v,j)=>v+(to[j]-v)*i/samples);
          assert.ok(layout.traversable(...p,.46),id+' '+p);
          const crossing=layout.crossings.find(c=>contains(c,...p));
          if (crossing) crossings.add(crossing.id);
          assert.ok(crossing||!layout.roadAt(...p),id+' '+p);
          const y=layout.surfaceAt(...p);
          assert.ok(y<=(layout.native.streetElevationCap??Infinity),id+' '+p);
          assert.ok(previousHeight===undefined||Math.abs(y-previousHeight)<=(layout.native.routeHeightStep??.25),id+' '+p);
          previousHeight=y;
        }
      }
      assert.deepEqual([...crossings],[...mission.crossings],id);
      for (const {point,along} of mission.checkpoints) {
        assert.ok(along>previousAlong+19&&along<route.total-17,id);
        assert.ok(layout.traversable(...point,.46)&&!layout.roadAt(...point),id);
        previousAlong=along;
      }
    }
  }
});

test('a long-distance Episode accepts the finish only after ordered checkpoints',()=>{
  const sim=new CityEngine({episodeId:'native-06-e21',domain:'ideal',sensors:[]});
  sim.actors=[];
  sim.world.advanceTraffic=()=>[];
  const setPosition=([x,z])=>{
    Object.assign(sim.player,{x,z,y:sim.world.surfaceAt(x,z),speed:0});
    sim.advanceSteps({brake:true});
  };
  const goal=sim.task.points.at(-1);
  const checkpoints=sim.task.checkpoints;
  setPosition(goal);
  assert.equal(sim.status,'running');
  assert.ok(sim.navigation().remaining>sim.route.total*.5);
  setPosition(checkpoints[1].point);
  assert.equal(sim.checkpointsPassed,0);
  for(const {point} of checkpoints) setPosition(point);
  assert.deepEqual(sim.snapshot().checkpointProgress,{passed:checkpoints.length,total:checkpoints.length});
  setPosition(goal);
  assert.equal(sim.status,'success');
  assert.equal(sim.observePolicy().mission.nextCheckpoint,checkpoints.length);
});

test('the stop-and-resume actor pauses at a waypoint and continues',()=>{
  const distant=new CityEngine({episodeId:'native-02-s10'});
  for(let i=0;i<120;i++)distant.step({throttle:0,turn:0},1);
  assert.ok(!distant.actors.find(a=>a.id==='social-pausing').social.pausedAtWaypoint);

  const sim=new CityEngine({episodeId:'native-04-s10'});
  const actor=()=>sim.actors.find(a=>a.id==='social-pausing');
  for(let i=0;i<240&&!actor().social.pausedAtWaypoint;i++)sim.step({throttle:0,turn:0},1);
  assert.ok(actor().social.pausedAtWaypoint);
  for(let i=0;i<10;i++)sim.step({throttle:0,turn:0},1);
  const {x,z}=actor();
  for(let i=0;i<35;i++)sim.step({throttle:0,turn:0},1);
  assert.equal(distance([x,z],[actor().x,actor().z]),0);
  for(let i=0;i<100;i++)sim.step({throttle:0,turn:0},1);
  assert.ok(distance([x,z],[actor().x,actor().z])>.5);
});
