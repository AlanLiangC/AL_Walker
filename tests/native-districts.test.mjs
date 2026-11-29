import assert from 'node:assert/strict';
import test from 'node:test';
import { CityEngine } from '../src/engine.mjs';
import { contains, distance } from '../src/math.mjs';
import { challengeCatalog, episodeCatalog, nativeDistricts, socialCatalog } from '../src/scene-families.mjs';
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
