import assert from 'node:assert/strict';
import test from 'node:test';
import { CityEngine } from '../src/engine.mjs';
import { visualState } from '../src/visual-state.mjs';

test('pedal motion follows travel and holds when a cyclist stops',()=>{
  const engine=new CityEngine({episodeId:'waterfront-01-s14',robotId:'go2',domain:'outdoor',sensors:[]});
  const bike=engine.actors.find(a=>a.kind==='bike');
  const sample=()=>visualState(engine,null).actors.find(a=>a.id===bike.id);
  assert.ok(bike);
  const initial=bike.progress;
  const first=sample().cyclePhase;
  assert.ok(first>=0&&first<1);
  engine.presentationTime=37;
  assert.equal(sample().cyclePhase,first);
  bike.progress=initial+Math.PI*.338;
  const second=sample().cyclePhase;
  assert.ok(Math.abs((second-first+1)%1-.25)<1e-8);
  bike.progress=initial+4*Math.PI*.338;
  assert.ok(Math.abs(sample().cyclePhase-first)<1e-8);
  for(const a of visualState(engine,null).actors){
    assert.equal('cyclePhase' in a,a.mesh.startsWith('bike:'));
  }
});
