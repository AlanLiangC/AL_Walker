import { CityEngine } from '../src/engine.mjs';
import { areaDistance, clamp, contains, distance, heading, wrap } from '../src/math.mjs';
import { crossingsOnRoute } from '../src/navigation.mjs';
import { trafficBox } from '../src/traffic.mjs';

function segmentCrossings(route,world) {
  return route.segments.map(segment=>{
    const [a,b]=segment.from,[u,v]=segment.to;
    const horizontal=b===v;
    return world.crossings.filter(c=>{
      if(world.layout?.native&&c.polygon) {
        const length=Math.hypot(u-a,v-b),steps=Math.max(1,Math.ceil(length/.4));
        return Array.from({length:steps+1},(_,i)=>[a+(u-a)*i/steps,b+(v-b)*i/steps])
          .some(([x,z])=>areaDistance(c,x,z)<1.5);
      }
      if (c.routeEndpoints) {
        const [from,to]=c.routeEndpoints;
        return (distance(from,[a,b])<.01&&distance(to,[u,v])<.01)
          || (distance(from,[u,v])<.01&&distance(to,[a,b])<.01);
      }
      const x=(c.x1+c.x2)/2,z=(c.z1+c.z2)/2;
      return horizontal ? Math.abs(z-b)<.25&&x>Math.min(a,u)&&x<Math.max(a,u)
        : Math.abs(x-a)<.25&&z>Math.min(b,v)&&z<Math.max(b,v);
    });
  });
}

function crossingOccupied(c,actors) {
  if (c.polygon) return actors.some(actor=>actor.kind!=='pedestrian'&&areaDistance(c,actor.x,actor.z)<2.45);
  const horizontalRoad=c.x2-c.x1<c.z2-c.z1;
  return actors.some(actor=>{
    if (actor.kind==='pedestrian') return false;
    const extent=actor.kind==='van'?4.19:actor.kind==='bike'?2.28:3.91;
    if (horizontalRoad) {
      return actor.z>=c.z1-.3&&actor.z<=c.z2+.3
        &&Math.abs(actor.x-(c.x1+c.x2)/2)<extent;
    }
    return actor.x>=c.x1-.3&&actor.x<=c.x2+.3
      &&Math.abs(actor.z-(c.z1+c.z2)/2)<extent;
  });
}

function crowdAhead(player,actors,course,range,halfWidth) {
  const [x,z]=course;
  return actors.some(actor=>{
    if (!actor.id.startsWith('flow-')) return false;
    const dx=actor.x-player.x,dz=actor.z-player.z;
    const along=dx*x+dz*z;
    if (along<.3||along>range) return false;
    const side=dz*x-dx*z;
    const projected=side-actor.speed*(Math.cos(actor.yaw)*x+Math.sin(actor.yaw)*z)*.95;
    return Math.min(side,projected)<halfWidth&&Math.max(side,projected)>-halfWidth;
  });
}

function routeAction(engine,segment,crossings,passages) {
  const { player:p,world,domain,robot }=engine;
  const distance=Math.hypot(segment.to[0]-p.x,segment.to[1]-p.z);
  const course=[Math.sin(segment.yaw),-Math.cos(segment.yaw)];
  const projected=(p.x-segment.from[0])*course[0]+(p.z-segment.from[1])*course[1];
  const strongWind=passages&&domain.weather?.wind>=.12;
  let target=segment.to;
  if(world.layout?.native) {
    const preview=passages ? (strongWind ? .18 : .27) : .7;
    const along=clamp(projected+preview,0,segment.length);
    target=segment.from.map((v,i)=>v+course[i]*along);
  }
  const slip=passages&&domain.weather?Math.atan2(domain.weather.wind*Math.sin(
    (engine.time+domain.delayMs/1000)*1.65+domain.windPhase),1):0;
  const delta=wrap(heading([p.x,p.z],target)-slip-p.yaw);
  let desired=Math.min(1.54,Math.max(.22,distance*1.85));
  if(world.layout?.native)desired=Math.min(desired,.92,Math.max(.16,distance*.65));
  if(passages)desired=Math.min(desired,strongWind ? .71 : .82,Math.max(.13,distance*.55));
  const look=[p.x+course[0]*1.35,p.z+course[1]*1.35];
  const zone=world.layout.zones.find(z=>contains(z,p.x,p.z)||contains(z,...look));
  if (zone) desired=Math.min(desired,zone.speed-.092);
  let wait=false;
  const crossingDistances=passages?passages.map(({crossing,entry,exit})=>({crossing,
    ahead:entry-segment.start-projected,after:segment.start+projected-exit,
  })):crossings.map(c=>{
    const horizontal=Math.abs(course[0])>.5;
    const along=horizontal?p.x:p.z;
    const dir=horizontal?course[0]:course[1];
    const projection=c.polygon?.map(([x,z])=>(x-p.x)*course[0]+(z-p.z)*course[1]);
    const [minimum,maximum]=horizontal?[c.x1,c.x2]:[c.z1,c.z2];
    return {crossing:c,ahead:projection?Math.min(...projection):dir>0?minimum-along:along-maximum,
      after:projection?-Math.max(...projection):dir>0?along-maximum:minimum-along};
  });
  for (const {crossing:c,ahead,after} of crossingDistances) {
    if (after>.4||ahead>3) continue;
    desired=Math.min(desired,c.speed-.09);
    if (ahead<=0) continue;
    const signal=world.crossingSignal(engine.time,c);
    if (ahead<1.15&&signal.state==='full-stop'&&!engine.context.stopReady) wait=true;
    if (ahead<1.2&&(signal.state==='stop'||signal.state==='walk'&&signal.remaining<1.55)) wait=true;
    if (ahead<1.35&&crossingOccupied(c,engine.actors)) wait=true;
  }
  if (engine.context.yieldTarget) desired=Math.min(desired,.73);
  if(world.layout?.native) {
    for(const actor of engine.actors) {
      if(actor.kind!=='pedestrian')continue;
      const dx=actor.x-p.x,dz=actor.z-p.z,along=dx*course[0]+dz*course[1];
      const side=Math.abs(dx*course[1]-dz*course[0]);
      if(along>0&&along<1.35+Math.max(0,p.speed)*.5&&side<robot.radius+.4)wait=true;
    }
  }
  if(passages) {
    for(const actor of engine.actors) {
      if(actor.kind==='pedestrian'||Math.abs(actor.y-p.y)>1.7)continue;
      const extent=(actor.dimensions?.[1]??4.2)/2+2;
      if(Math.hypot(actor.x-p.x,actor.z-p.z)>extent+3)continue;
      const box=trafficBox(actor,true);
      const distanceAhead=Math.min(distance,Math.max(.55,Math.max(0,p.speed)*.7));
      if([.35,.7,1].some(t=>areaDistance(box,p.x+course[0]*distanceAhead*t,p.z+course[1]*distanceAhead*t)<robot.radius+.12))wait=true;
    }
  }
  if (world.scenario.streams) {
    if (crowdAhead(p,engine.actors,course,5.5,2.6)) desired=Math.min(desired,.66);
    if (crowdAhead(p,engine.actors,course,1.15+Math.max(0,p.speed)*.76,robot.radius+.41)) wait=true;
  }
  const turnThreshold=world.layout?.native ? .30 : .52;
  const brake=wait||Math.abs(delta)>turnThreshold;
  const turn=(delta*(domain.field?1.95:6)-p.yawRate*(domain.field?.31:0))/robot.turn;
  return { brake, throttle:brake?0:desired/(robot.speed*domain.speedGain),turn:clamp(turn,-1,1) };
}

export function runEpisode(episodeId,robotId,onStep) {
  const engine=new CityEngine({ episodeId,robotId,sensors:[] });
  const {route,world}=engine;
  const passages=world.route?.checkpoints?crossingsOnRoute(route,world.crossings):null;
  const crossings=passages?null:segmentCrossings(route,world);
  let i=0;
  while (engine.status==='running') {
    const p=engine.player;
    const segment=route.segments[i];
    if (Math.hypot(segment.to[0]-p.x,segment.to[1]-p.z)<(world.layout?.native ? .08 : .19)&&i<route.segments.length-1) {
      i++;
      continue;
    }
    const action=routeAction(engine,segment,crossings?.[i],passages);
    onStep?.(engine,action);
    engine.advanceSteps(action);
  }
  return engine.snapshot();
}
