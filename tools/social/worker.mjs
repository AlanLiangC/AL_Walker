// One isolated, synchronous simulation per stdin/stdout channel. Rendering is
// requested separately with the immutable visual state, using the same tick.
import {createInterface} from 'node:readline';
import {CityEngine,STEP_SECONDS} from '../../src/engine.mjs';
import {visualState} from '../../src/visual-state.mjs';
import {sensorPose} from '../../src/sensors.mjs';
import {rigMotion} from '../../src/domain.mjs';

function round1(v) { return Math.round(v * 10) / 10; }
function boxArr(r) { return [round1(r.x1), round1(r.z1), round1(r.x2), round1(r.z2)]; }
function polyArr(p) { return p.map(([x, z]) => [round1(x), round1(z)]); }
function shapeItem(r) {
  if (r.polygon && r.polygon.length >= 3) return { p: polyArr(r.polygon) };
  return { b: boxArr(r) };
}
function buildDistrictMap(engine) {
  const { layout, bounds, crossings } = engine.world;
  const rpts = engine.policyRoute ?? engine.task.points;
  const rx1 = Math.min(...rpts.map(p => p[0])) - 55, rx2 = Math.max(...rpts.map(p => p[0])) + 55;
  const rz1 = Math.min(...rpts.map(p => p[1])) - 55, rz2 = Math.max(...rpts.map(p => p[1])) + 55;
  const nearRoute = r => {
    if (r.x1 != null) return r.x2 >= rx1 && r.x1 <= rx2 && r.z2 >= rz1 && r.z1 <= rz2;
    if (r.polygon?.length) return r.polygon.some(([x, z]) => x >= rx1 && x <= rx2 && z >= rz1 && z <= rz2);
    return true;
  };
  const out = {
    name: layout.name ?? engine.world.episode?.sceneId ?? '',
    bounds: boxArr(bounds),
    evalTrack: engine.evalTrack ?? 'track-c',
    guidanceLevel: engine.guidanceLevel ?? 'precise',
    corridorWidthM: engine.corridorWidthM ?? 1.8,
    policyRoute: rpts.map(([x, z]) => [round1(x), round1(z)]),
    macroWaypoints: (engine.macroWaypoints ?? rpts).map(([x, z]) => [round1(x), round1(z)]),
    start: engine.task.points[0].map(round1),
    goal: engine.task.points.at(-1).map(round1),
    checkpoints: (engine.checkpoints ?? []).map(c => [round1(c.point[0]), round1(c.point[1])]),
    water: (layout.water ?? []).filter(nearRoute).map(shapeItem),
    plazas: (layout.plazas ?? []).filter(nearRoute).map(boxArr),
    cycleLanes: (layout.cycleLanes ?? []).filter(nearRoute).map(boxArr),
    restricted: (layout.restricted ?? []).filter(nearRoute).map(r => [...boxArr(r), r.kind ?? 'work-zone']),
    crossings: (crossings ?? []).filter(nearRoute).map(c => ({ ...shapeItem(c), m: c.mode ?? 'yield' })),
    buildings: (layout.buildings ?? []).filter(nearRoute).slice(0, 320).map(shapeItem),
    roads: [],
    walkways: [],
    sidewalks: [],
  };
  if (layout.native) {
    out.roads = (layout.native.roadStrips ?? []).filter(nearRoute).slice(0, 420).map(shapeItem);
    const ped = layout.native.walkways?.length ? layout.native.walkways : (layout.native.navmesh ?? []);
    out.walkways = ped.filter(p => p.area !== 3 && nearRoute(p)).slice(0, 520).map(shapeItem);
  } else if (layout.authored) {
    out.roads = (layout.authored.strips ?? layout.roads ?? []).map(shapeItem);
    out.sidewalks = (layout.authored.sidewalks ?? []).map(polyArr);
  } else {
    out.roads = (layout.roads ?? []).map(shapeItem);
    out.walkways = (layout.edges ?? []).map(edge => {
      const a = layout.nodes[edge.from], b = layout.nodes[edge.to];
      return { b: [round1(Math.min(a.x, b.x) - 1.7), round1(Math.min(a.z, b.z) - 1.7),
                   round1(Math.max(a.x, b.x) + 1.7), round1(Math.max(a.z, b.z) + 1.7)] };
    });
  }
  return out;
}

function renderState(engine) {
  const rgb=engine.sensors.find(s=>s.type==='rgb');
  const rig=rigMotion(engine.player,engine.time,engine.domain,engine.world.surfaceAt,engine.world.bounds);
  const pose=sensorPose(engine.player,rgb??{forward:0,right:0,height:.66,yaw:0,pitch:0},rig);
  const eye=[pose.x,pose.y,pose.z],f=[Math.sin(pose.yaw),-Math.cos(pose.yaw)];
  return visualState(engine,{eye,target:[pose.x+f[0]*4,pose.y+Math.tan(pose.pitch)*4,pose.z+f[1]*4],
    fov:rgb?.fov??86,far:160});
}

let engine,snapshot,sensorConfig,done=false,terminateOnCritical=true;
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})) {
  let request;
  try {
    request=JSON.parse(line);
    if(request.command==='close')break;
    let reward=0;
    let isReset=false;
    if(request.command==='reset') {
      isReset=true;
      engine=new CityEngine(request.config);done=false;
      const nativeSensors=!!request.config?.synchronousNative;
      terminateOnCritical=request.config?.terminateOnCritical??true;
      if(nativeSensors)engine.sensors=engine.sensors.map(s=>
        ['rgb','depth','lidar'].includes(s.type)?{...s,rateHz:20,latencyMs:0}:s);
      sensorConfig=nativeSensors?engine.sensors.filter(s=>!['rgb','depth','lidar'].includes(s.type)):engine.sensors;
      snapshot=engine.snapshot();
    }
    else if(request.command==='step') {
      if(!engine)throw Error('reset required');
      if(done)throw Error('episode finished; reset required');
      const old=snapshot,oldRemaining=old.navigation.remaining;
      engine.step(request.action,request.ticks??1);
      const next=snapshot=engine.snapshot();
      reward=(oldRemaining-next.navigation.remaining)*.15-(next.time-old.time)*.015
        -(next.social.personalSpacePersonSeconds-old.social.personalSpacePersonSeconds)*.4
        -(next.social.groupIntrusions-old.social.groupIntrusions)*2
        -(old.score-next.score)*.15
        -next.events.slice(old.events.length).filter(e=>e.critical).length*25
        +(next.status==='success'?10:0);
    } else if(request.command!=='observe')throw Error('unknown command');
    if(!engine)throw Error('reset required');
    const critical=terminateOnCritical&&snapshot.events.some(e=>e.critical);
    done=snapshot.status!=='running'||critical;
    const result={id:request.id,observation:engine.observePolicy(undefined,sensorConfig),reward,
      terminated:critical||snapshot.status!=='running'&&snapshot.reason!=='timeout',truncated:snapshot.reason==='timeout',
      info:{simTick:engine.ticks,stepSeconds:STEP_SECONDS,status:snapshot.status,reason:snapshot.reason,
        score:snapshot.score,events:snapshot.events,social:snapshot.social,behaviorVersion:snapshot.behaviorVersion,
        referenceLengthM:engine.route.total,referenceRemainingM:snapshot.navigation.remaining,
        distanceTraveledM:snapshot.traveled,
        ...(isReset?{districtMap:buildDistrictMap(engine)}:{}),
        ...(snapshot.checkpointProgress?{checkpointProgress:snapshot.checkpointProgress}:{}),
        ...(critical?{trainingTermination:'critical-rule'}:{})},
      ...(request.includeVisual!==false?{visual:renderState(engine)}:{})};
    process.stdout.write(JSON.stringify(result)+'\n');
  }catch(error){process.stdout.write(JSON.stringify({id:request?.id,error:error.message})+'\n');}
}
