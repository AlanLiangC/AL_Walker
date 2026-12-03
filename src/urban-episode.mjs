import { OPEN_SPEED } from './rules.mjs';
import { areaDistance, contains } from './math.mjs';
import { buildNaturalGuidance, degradeRoute, evalTrackFromGuidance, extractLegalMacroWaypoints, guidanceFromEvalTrack } from './navigation.mjs';
import { benchmarkVersion, challengeVersion, findEpisode, nativeExtendedRoutes, scenarios } from './scene-families.mjs';
import { getUrbanScene } from './urban-scene.mjs';
import { trafficThreat, urbanSignal, urbanTraffic } from './urban-traffic.mjs';
import { encounterTracks } from './social-encounters.mjs';
import { crossingEncounters, encounterMinimum } from './social-scenarios.mjs';

const restrictionText={ 'work-zone':'围挡内施工区','loading-zone':'装卸作业区' };
const zoneDistance=(actor,box)=>areaDistance(box,actor.x,actor.z);

function trackRule(engine,code,active,dt,threshold,player,detail) {
  const before=engine.ruleExposure[code]??0;
  const elapsed=active?before+dt:0;
  engine.ruleExposure[code]=elapsed;
  if (elapsed>=threshold&&before<threshold) engine.penalize(code,detail,player);
}

function incomingTraffic(crossing,actors) {
  const x=(crossing.x1+crossing.x2)/2,z=(crossing.z1+crossing.z2)/2;
  return actors.some(actor=>{
    if (actor.kind==='pedestrian'||actor.speed<=.55||zoneDistance(actor,crossing)>=1.20) return false;
    const toward=(x-actor.x)*Math.sin(actor.yaw)-(z-actor.z)*Math.cos(actor.yaw);
    return toward>-.4;
  });
}

function checkUrbanRules(engine,player,actors,dt) {
  const {world}=engine;
  const {x,z}=player;
  const inside=area=>contains(area,x,z);
  const crossing=world.crossings.find(inside);
  const road=world.layout.roadAt ? world.layout.roadAt(x,z) : world.layout.roads.find(inside);
  const lane=world.layout.cycleLanes.some(inside)&&!crossing;
  const restricted=world.layout.restricted.find(inside);
  const speedZone=world.layout.zones.find(inside);
  const speed=Math.abs(player.speed);
  const speedLimit=crossing?.speed ?? (lane ? 1.05 : speedZone?.speed ?? OPEN_SPEED);
  const approaching=world.crossings.find(c=>c.mode==='stop'&&zoneDistance(player,c)<1.8);
  if (approaching?.id!==engine.stopApproach?.id) engine.stopApproach=approaching?{id:approaching.id,hold:0,stopped:false}:null;
  const stop=engine.stopApproach;
  if (stop&&!crossing) {
    stop.hold=speed<.13 ? stop.hold+dt : 0;
    if (stop.hold>=.45) stop.stopped=true;
  }
  const before=world.crossings.find(c=>contains(c,engine.player.x,engine.player.z));
  if (crossing&&crossing.id!==before?.id) {
    const state=world.crossingSignal(engine.time,crossing).state;
    if (state==='stop') engine.penalize(crossing.mode==='guard'?'guard-closed':'red-light',crossing.name,player);
    if (state==='full-stop'&&!stop?.stopped) engine.penalize('stop-sign',crossing.name,player);
    if (state==='full-stop'&&stop) stop.stopped=false;
    if (state==='yield'&&incomingTraffic(crossing,actors)) {
      engine.penalize('unsafe-gap',crossing.name,player);
    }
  }
  const yieldTarget=trafficThreat(player,actors,world.scenario.streams?3.5:world.scenario.crowd?3.2:2.6);
  trackRule(engine,'jaywalk',!!road&&crossing?.road!==road.id,dt,dt,player,road?.name);
  for (const [code,detail] of Object.entries(restrictionText)) {
    trackRule(engine,code,restricted?.kind===code,dt,dt,player,detail);
  }
  trackRule(engine,'cycle-lane',lane,dt,.65,player,'沿道路设置的专用非机动车道');
  trackRule(engine,'no-yield',yieldTarget&&speed>.88,dt,.4,player);
  trackRule(engine,'group-cut',(engine.socialMetrics?.activeGroups?.size??0)>0&&speed>.25,dt,.35,player,'穿行同行群体或交谈圈');
  trackRule(engine,'personal-space',engine.socialMetrics?.insidePersonalSpace&&speed>.88,dt,.35,player);
  const lingerDanger=!!crossing&&speed<.16&&(world.crossingSignal(engine.time,crossing).state==='stop'||incomingTraffic(crossing,actors));
  trackRule(engine,'crosswalk-linger',lingerDanger,dt,4.5,player,crossing?.name);
  trackRule(engine,'speeding',speed>speedLimit+.10,dt,.70,player,crossing?.name??speedZone?.name);
  return { speedLimit,yieldTarget,crossing:crossing?.id??null,zone:speedZone?.name??null,
    stopReady:!!stop?.stopped };
}

function chooseChallengeRoute(layout,episode,scenario) {
  const routes=layout.routes.map((route,index)=>({route,index}));
  const signalRoutes=layout.district&&scenario.id==='gridlock'?routes.filter(({route})=>
    route.crossings.some(id=>layout.crossings.find(c=>c.id===id)?.mode==='signal')):[];
  const ranked=(signalRoutes.length?signalRoutes:routes).sort((a,b)=>{
    const score=item=>scenario.streams
      ? (item.points.length-item.crossings.length)*10+item.crossings.length*5+item.length*.07
      : item.crossings.length*17+item.length*.11;
    return score(b.route)-score(a.route);
  });
  return ranked[episode.seed%Math.min(3,ranked.length)];
}

export function urbanEpisode(episodeId,seedOverride,evalTrackOverride=null) {
  const episode=findEpisode(episodeId);
  if (!episode) throw new RangeError('未知 Episode '+episodeId);
  const layout=getUrbanScene(episode.sceneId);
  const scenario=scenarios.find(item=>item.id===episode.scenario);
  const extreme=episode.difficulty==='extreme';
  const routes=episode.routeTier==='extended'?nativeExtendedRoutes.get(episode.sceneId):layout.routes;
  let { route,index:routeIndex }=extreme ? chooseChallengeRoute(layout,episode,scenario)
    : { route:routes[episode.routeIndex],index:episode.routeIndex };
  if(scenario.social) {
    const choices=layout.routes.map((r,index)=>({route:r,index}));
    choices.sort((a,b)=>((a.index-episode.routeIndex+20)%20)-((b.index-episode.routeIndex+20)%20));
    const match=choices.find(({route:r})=>{
      if(crossingEncounters.includes(scenario.encounter)&&
        !r.crossings.some(id=>layout.crossings.find(c=>c.id===id)?.mode===scenario.encounter))return false;
      const placement=encounterTracks(layout,r,scenario).placement;
      return placement?.status==='placed'&&placement.participants>=encounterMinimum(scenario);
    });
    if(match){route=match.route;routeIndex=match.index;}
  }
  const seed=seedOverride??episode.seed;
  const phase=(seed%97)/5+(episode.scenario==='staggered'?9:0);
  const validTracks=new Set(['track-a','track-b','track-c']);
  const guidanceLevel=(evalTrackOverride&&validTracks.has(evalTrackOverride))
    ? guidanceFromEvalTrack(evalTrackOverride)
    : (episode.guidanceLevel??'precise');
  const evalTrack=evalTrackFromGuidance(guidanceLevel);
  const corridorWidthM=evalTrack==='track-a'?9.0:evalTrack==='track-b'?6.5:1.8;
  const routeCrossings=route.crossings.map(id=>layout.crossings.find(c=>c.id===id)).filter(Boolean);
  const policyPoints=degradeRoute(route.points,guidanceLevel,seed,routeCrossings,layout.roads??[]);
  const macroWaypoints=evalTrack==='track-c'
    ? route.points.map(p=>p.slice())
    : extractLegalMacroWaypoints(route.points,layout.roads??[],{ minSpacingM:22.0, cornerMinSpacingM:14.0, seed, jitterM:evalTrack==='track-a'?0.30:0.0 });
  const guidanceHint=buildNaturalGuidance(policyPoints,guidanceLevel,routeCrossings);
  const task={
    id:episodeId,name:scenario.name,from:'路点 '+String(route.start+1).padStart(2,'0'),to:'路点 '+String(route.goal+1).padStart(2,'0'),
    description:layout.name+'中的 '+Math.round(route.length)+' 米通行任务。',
    conditions:[...new Set(routeCrossings.map(c=>c.name))].join(' · ')||'无机动车道穿越',
    limit:Math.ceil(((layout.native?route.length/.8+Math.max(0,route.points.length-2)*1.5:route.length/1.04)
      +route.crossings.length*26+11)*scenario.slack+(scenario.streams??0)*13+(evalTrack==='track-a'?24:evalTrack==='track-b'?14:0)),
    seed:episode.seed,points:route.points,policyPoints,macroWaypoints,evalTrack,guidanceLevel,corridorWidthM,guidanceHint,
    ...(route.checkpoints?{checkpoints:route.checkpoints,checkpointRadius:1.6}:{}),
  };
  return {
    id:'urban',episode:{ ...episode,routeIndex,evalTrack,guidanceLevel },scenario,layout,route,tasks:[task],bounds:layout.bounds,colliders:layout.colliders,
    ...(layout.profiles?{profiles:layout.profiles}:{}),
    crossings:layout.crossings,surfaceAt:layout.surfaceAt,traversable:layout.traversable,paved:()=>true,goalRadius:1.18,
    crossingSignal:(time,crossing)=>urbanSignal(time,crossing,phase),
    checkRules:checkUrbanRules,...urbanTraffic(layout,episode,scenario,seed,phase,route),
  };
}

export function describeUrbanEpisode(id) {
  const world=urbanEpisode(id);
  const task=world.tasks[0];
  const {route}=world;
  const crossingObjs=route.crossings.map(cid=>world.crossings.find(c=>c.id===cid)).filter(Boolean);
  const ruleTags=[
    ...new Set([
      ...crossingObjs.map(c=>c.mode),
      ...(world.layout.restricted?.map(r=>r.kind)??[]),
      ...(world.layout.cycleLanes?.length?['cycle-lane']:[]),
      ...(world.layout.zones?.length?['speed-zone']:[]),
      ...(world.scenario.social?['social']:[]),
      ...(task.guidanceLevel&&task.guidanceLevel!=='precise'?[task.guidanceLevel]:[]),
      ...(task.evalTrack?[task.evalTrack]:[]),
    ]),
  ];
  const extension={
    ...(world.episode.difficulty?{challengeVersion}:{}),
    population:world.population,
    ...(world.socialEncounter?{socialEncounter:world.socialEncounter}:{}),
  };
  return structuredClone({ ...world.episode,benchmarkVersion,
    backend:world.layout.native?'native':'synthetic',
    family:world.layout.family.id,
    familyName:world.layout.family.name,
    evalTrack:task.evalTrack??'track-c',
    guidanceLevel:task.guidanceLevel??'precise',
    corridorWidthM:task.corridorWidthM??1.8,
    guidanceHint:task.guidanceHint??null,
    clutterLevel:world.episode.clutterLevel??'moderate',
    difficulty:world.episode.difficulty??'medium',
    ruleTags,
    sceneDesignVersion:world.layout.designVersion??(world.layout.authored?'authored-street-v1':'citynav-scatter-v1'),
    ...extension,points:task.points,policyPoints:task.policyPoints,macroWaypoints:task.macroWaypoints,length:route.length,
    ...(task.checkpoints?{turns:route.turns,checkpoints:task.checkpoints.map(c=>c.point),checkpointRadius:task.checkpointRadius}:{}),
    maxSeconds:task.limit,crossings:crossingObjs,speedZones:world.layout.zones,restricted:world.layout.restricted });
}
