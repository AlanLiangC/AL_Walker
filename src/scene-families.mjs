// A divider is the gap between successive pedestrian rows (h) or columns (v).
// Roads run along the entire divider. Walkway edges bridge them at marked crossings.
import { crossingEncounters, nativeSocialScenarios, socialScenarios } from './social-scenarios.mjs';
import nativeCity from './native-city-map.mjs';
import nativeDistrictRoutes from './native-district-routes.mjs';
import jiadingRoutes from './native-town-c-routes.mjs';
import campusRoutes from './native-town15-routes.mjs';
import extendedRoutes from './native-extended-routes.mjs';
import { nativeMapFor } from './native-maps.mjs';
export const sceneFamilies = [
  { id:'boulevard', name:'城市主干道', h:[1],v:[1], modes:['signal','yield'], edge:'normal', surface:'paving', density:5, color:'#afb9c2', facility:'commercial' },
  { id:'oldtown', name:'老城窄巷', h:[0,2],v:[], modes:['yield','stop'], edge:'narrow', surface:'brick', density:8, color:'#bb9e84', facility:'commercial' },
  { id:'school', name:'校门与学区', h:[1],v:[2], modes:['guard','signal','stop'], edge:'school', surface:'paving', density:4, color:'#c4a789', facility:'school' },
  { id:'transit', name:'公交换乘站', h:[0,2],v:[1], modes:['signal','yield','stop'], edge:'transit', surface:'paving', density:4, color:'#99abbc', facility:'transit' },
  { id:'works', name:'施工改道区', h:[1],v:[0,3], modes:['signal','stop','yield'], edge:'works', surface:'concrete', density:5, color:'#beb6a5', facility:'works' },
  { id:'park', name:'城市公园', h:[],v:[2], modes:['yield','stop'], edge:'park', surface:'paving', density:1, color:'#acb69b', facility:'park' },
  { id:'waterfront', name:'滨水栈道', h:[0],v:[], modes:['signal','yield'], edge:'bike', surface:'paving', density:2, color:'#aab9b8', facility:'water' },
  { id:'market', name:'市场与步行街', h:[2],v:[0,3], modes:['stop','yield','signal'], edge:'crowd', surface:'brick', density:4, color:'#c7ab92', facility:'market' },
  { id:'clinic', name:'医院落客区', h:[1],v:[2], modes:['yield','stop','signal'], edge:'clinic', surface:'concrete', density:5, color:'#babeba', facility:'clinic' },
  { id:'office', name:'办公区街网', h:[0,2],v:[1,3], modes:['signal','stop','yield'], edge:'bike', surface:'paving', density:7, color:'#9eadba', facility:'commercial' },
  { id:'campus', name:'校园共享通道', h:[],v:[], modes:[], edge:'shared', surface:'paving', density:3, color:'#bcb197', facility:'school' },
  { id:'depot', name:'物流园出入口', h:[1],v:[0,2], modes:['stop','yield','signal'], edge:'loading', surface:'concrete', density:5, color:'#a6a6a0', facility:'works' },
  { id:'nightmarket', name:'夜市与小吃街', h:[2],v:[1], modes:['stop','yield'], edge:'nightmarket', surface:'brick', density:7, color:'#b0826a', facility:'market' },
  { id:'plaza', name:'枢纽商业广场', h:[0,2],v:[1,3], modes:['signal','yield','stop'], edge:'plaza', surface:'paving', density:5, color:'#aeb8c2', facility:'commercial' },
  { id:'bistro', name:'餐馆街区', authored:true, edge:'crowd', surface:'paving', density:8, color:'#b4a58e', facility:'commercial' },
  ...(nativeCity?[{id:'native',name:'原生城市街区',native:true,authored:true,
    modes:[...new Set(nativeCity.crossings.map(c=>c.mode))],edge:'crowd',surface:'paving',density:8,color:'#a9afb4',facility:'commercial'}]:[]),
];

export const sceneVariants = [
  { name:'中心街坊', stretch:[1,1], blocked:['h2-1'], crossing:'mixed', traffic:1 },
  { name:'南门入口', stretch:[1.08,.92], blocked:['v1-1','h0-2'], crossing:'alternate', traffic:1.12 },
  { name:'东西走廊', stretch:[1.2,.84], blocked:['h1-0','h0-2','v3-1'], crossing:'mixed', traffic:.92 },
  { name:'内街小区', stretch:[.88,1.16], blocked:['v1-1','v2-1','h1-2'], crossing:'alternate', traffic:.86 },
  { name:'外缘通道', stretch:[1.12,1.08], blocked:['v2-0','h2-0','h1-2'], crossing:'mixed', traffic:1.18 },
  { name:'支路换乘', stretch:[.94,1.12], blocked:['h1-1','v3-0'], crossing:'alternate', traffic:1.22 },
  { name:'北广场', stretch:[1.14,.91], blocked:['v0-1','h2-1','v3-2'], crossing:'mixed', traffic:1.02 },
  { name:'斜向接驳', stretch:[.92,1.21], blocked:['h1-1','h2-2','v2-0'], crossing:'alternate', traffic:1.07 },
  { name:'狭窄绕行', stretch:[1.04,.97], blocked:['v1-1','h2-1','v3-1','h0-2'], crossing:'mixed', traffic:1.14 },
];

export const scenarios = [
  { id:'routine', name:'常规通行', density:1, slack:1.13 },
  { id:'commute', name:'通勤高峰', density:1.52, slack:1.23 },
  { id:'quiet', name:'低流量接驳', density:.64, slack:1.1 },
  { id:'courier', name:'配送交会', density:1.18, slack:1.15 },
  { id:'rush', name:'密集行人', density:1.24, crowd:true, slack:1.22 },
  { id:'staggered', name:'变化的信号相位', density:1.09, slack:1.24 },
  { id:'slow', name:'拥挤慢行', density:.88, crowd:true, slack:1.29 },
  { id:'wet', name:'湿地通行', density:.94, domain:'wet', slack:1.24 },
  { id:'night', name:'夜间低能见度', density:.73, domain:'night', slack:1.24 },
  { id:'deadline', name:'限时派送', density:.91, slack:1.02 },
  { id:'downpour', name:'暴雨强侧风', domain:'storm', density:1.36, slack:1.60 },
  { id:'whiteout', name:'暴雪与结冰', domain:'blizzard', density:1.03, slack:1.78 },
  { id:'zero-visibility', name:'浓雾穿行', domain:'fog', density:1.28, slack:1.48 },
  { id:'crowd-surge', name:'双向人潮瓶颈', domain:'outdoor', density:3.9, crowd:true, streams:3, slack:1.74 },
  { id:'gridlock', name:'多车道路口排队', domain:'outdoor', density:2.7, queueSize:5, slack:1.64 },
  { id:'storm-rush', name:'雨夜晚高峰', domain:'storm-night', density:3.4, queueSize:4, crowd:true, streams:2, slack:1.88 },
  ...socialScenarios,
  ...nativeSocialScenarios,
];

const scenarioById=new Map(scenarios.map(s=>[s.id,s]));
const pad=(n,width=2)=>String(n).padStart(width,'0');
export const benchmarkVersion='citynav-urban-v5-understanding';
export const socialBenchmarkVersion='citynav-social-v3';
export const challengeVersion='citynav-extreme-v2';
const nativeSplitFor=id=>({ 'native-01':'train','native-02':'train','native-03':'train',
  'native-04':'validation','native-05':'test','native-06':'test','native-07':'test' })[id]??'test';
const originalScenes=sceneFamilies.flatMap((family,f) => (family.authored?sceneVariants.slice(0,1):sceneVariants).map((variant,v) => {
  const sid=family.id+'-'+pad(v+1);
  const split=family.native?nativeSplitFor(sid):family.authored?'test':v<6?'train':v<7?'validation':'test';
  return { id:sid,name:family.name+' · '+variant.name,family:family.id,familyName:family.name,
    variant:v+1,split,seed:15023+f*24179+v*6271 };
}));
export const nativeDistricts=new Map([...nativeDistrictRoutes,...jiadingRoutes,...campusRoutes]
  .map((district,i)=>['native-'+pad(i+2),district]));
export const sceneCatalog=[...originalScenes,...Array.from(nativeDistricts,([id,district],i)=>({
  id,name:district.name,family:'native',familyName:'原生城市街区',variant:1,split:nativeSplitFor(id),seed:54317+i*6271,
  nativeMap:district.nativeMap,
}))];

// Systematic pairing of 20 urban episodes per scene across all 10 visual styles & 8 weather domains.
const standardSchedule=[
  // e01-e10 preserve original scenario IDs while pairing diverse urban times of day & weather looks.
  ['routine',null,'daylight'],
  ['commute',null,'golden-hour'],
  ['quiet',null,'midday'],
  ['courier',null,'overcast'],
  ['rush',null,'blue-hour'],
  ['staggered',null,'daylight'],
  ['slow',null,'overcast'],
  ['wet','wet','after-rain'],
  ['night','night','rainy-night'],
  ['deadline',null,'golden-hour'],
  // e11-e20 broaden coverage across dusk, dry night, fog, snow, storms, rush-hour crowds & traffic queues.
  ['commute','outdoor','dry-night'],
  ['zero-visibility','fog','morning-mist'],
  ['wet','wet','after-rain'],
  ['courier','outdoor','blue-hour'],
  ['rush','outdoor','golden-hour'],
  ['downpour','storm','after-rain'],
  ['whiteout','blizzard','light-snow'],
  ['crowd-surge','outdoor','overcast'],
  ['staggered','outdoor','midday'],
  ['storm-rush','storm-night','rainy-night'],
];

const challengeLooks={
  downpour:'after-rain',whiteout:'light-snow','zero-visibility':'morning-mist',
  'crowd-surge':'overcast',gridlock:'golden-hour','storm-rush':'rainy-night',
};

const socialWeatherCycle=[
  ['outdoor','daylight'],
  ['outdoor','golden-hour'],
  ['outdoor','overcast'],
  ['outdoor','blue-hour'],
  ['wet','after-rain'],
  ['fog','morning-mist'],
  ['night','rainy-night'],
  ['outdoor','dry-night'],
  ['blizzard','light-snow'],
  ['outdoor','midday'],
];

const standardEpisodes=sceneCatalog.flatMap((scene,index) => Array.from({length:20},(_,i) => {
  const isNative=scene.family==='native';
  let [scenarioId,domainOverride,look]=standardSchedule[i];
  // Native maps do not support the blizzard profile; use rain/wet instead.
  if (isNative&&scenarioId==='whiteout') [scenarioId,domainOverride,look]=['wet','wet','after-rain'];
  const scenario=scenarioById.get(scenarioId);
  const domain=domainOverride??scenario.domain??(i%3===0?'ideal':'outdoor');
  return { id:scene.id+'-e'+pad(i+1),sceneId:scene.id,sceneName:scene.name,split:scene.split,
    name:scenario.name,scenario:scenario.id,routeIndex:i,look,
    seed:(Math.imul(32519+index,22695477)+Math.imul(i+17,1103515245))>>>0,
    domain };
}));

export const nativeExtendedRoutes=new Map(Object.entries(extendedRoutes));
const extendedSchedule=[
  ['routine','outdoor','daylight'], ['commute','outdoor','golden-hour'],
  ['courier','outdoor','overcast'], ['wet','wet','after-rain'],
  ['rush','outdoor','blue-hour'], ['zero-visibility','fog','morning-mist'],
  ['downpour','storm','after-rain'], ['night','night','rainy-night'],
];
const extendedEpisodes=sceneCatalog.flatMap((scene,index) => (nativeExtendedRoutes.get(scene.id)??[]).map((route,i)=>{
  const [scenario,domain,look]=extendedSchedule[i];
  return {id:scene.id+'-e'+pad(i+21),sceneId:scene.id,sceneName:scene.name,split:scene.split,
    name:scenarioById.get(scenario).name,scenario,routeIndex:i,routeTier:'extended',domain,look,
    seed:(Math.imul(32519+index,22695477)+Math.imul(i+37,1103515245))>>>0};
}));
export const episodeCatalog=[...standardEpisodes,...extendedEpisodes];

const scenes=new Map(sceneCatalog.map(scene=>[scene.id,scene]));
const challengeScenes=[
  ['downpour',['boulevard-02','oldtown-06','transit-03','works-08','waterfront-07','market-05','clinic-09','office-07']],
  ['whiteout',['school-02','works-04','park-08','waterfront-05','clinic-07','office-02','campus-09','depot-08']],
  ['zero-visibility',['boulevard-08','oldtown-09','school-07','transit-05','park-01','market-07','clinic-03','depot-06']],
  ['crowd-surge',['school-03','transit-08','park-09','waterfront-04','market-02','market-09','campus-03','campus-07']],
  ['gridlock',['boulevard-04','school-09','transit-07','works-05','market-08','clinic-04','office-09','depot-07']],
  ['storm-rush',['boulevard-09','oldtown-04','school-08','transit-09','works-07','market-03','office-08','depot-03']],
];
const originalChallenges=challengeScenes.flatMap(([family,ids],i)=>ids.map((sceneId,j)=>{
  const scene=scenes.get(sceneId);
  const scenario=scenarioById.get(family);
  return { id:sceneId+'-x'+pad(i+1),sceneId,sceneName:scene.name,split:scene.split,
    name:scenario.name,scenario:family,difficulty:'extreme',look:challengeLooks[family],
    seed:(7627339+(i*8+j)*1357531)>>>0,domain:scenario.domain };
}));

// Cover every crossing mode (signal, yield, stop, guard) and ALL 14 synthetic + native families across train / validation / test splits.
const socialScenes=[
  // Train social & understanding scenes (all 14 synthetic families + native-01..03)
  'boulevard-01','oldtown-01','school-01','transit-01','works-02','park-01','waterfront-01',
  'market-01','clinic-02','office-03','campus-04','depot-01','nightmarket-01','plaza-01',
  ...(nativeCity?['native-01']:[]),
  // Validation social & understanding scenes (variant -07 across families + native-04)
  'boulevard-07','oldtown-07','school-07','transit-07','works-07','park-07','waterfront-07',
  'market-07','clinic-07','office-07','campus-07','depot-07','nightmarket-07','plaza-07',
  // Test social & understanding scenes (variant -08/-09 across families + native-05..07)
  'boulevard-08','oldtown-08','school-08','transit-08','works-08','park-08','waterfront-08',
  'market-09','clinic-08','office-08','campus-08','depot-08','nightmarket-08','plaza-08',
];
const crossingModes=district=>new Set(district.routes.flatMap(route=>route.crossings)
  .map(id=>nativeMapFor(district.nativeMap).crossings.find(crossing=>crossing.id===id).mode));
export const challengeCatalog=[...originalChallenges,...Array.from(nativeDistricts,([sceneId,district],j)=>
  ['downpour','zero-visibility','gridlock','storm-rush'].flatMap((id,i)=>{
    if(id==='gridlock'&&!crossingModes(district).has('signal'))return [];
    const scene=scenes.get(sceneId),scenario=scenarioById.get(id);
    return [{id:sceneId+'-x'+pad(i+1),sceneId,sceneName:scene.name,split:scene.split,
      name:scenario.name,scenario:id,difficulty:'extreme',look:challengeLooks[id],
      seed:(3650211+j*77171+i*196613)>>>0,domain:scenario.domain}];
  })).flat()];

const nativeDistrictKeys=[...nativeDistricts.keys()];
const socialEntries=[
  ...socialScenes.map((sceneId,j)=>({sceneId,routeSlot:j})),
  // Keep native district routeSlot aligned with the original 5-scene offset for stable benchmark IDs.
  ...nativeDistrictKeys.map((sceneId,k)=>({sceneId,routeSlot:5+k})),
];
export const socialCatalog=socialEntries.flatMap(({sceneId,routeSlot},j)=>
  [...socialScenarios,...(nativeDistricts.has(sceneId)?nativeSocialScenarios:[])].flatMap((scenario,i)=>{
  const scene=scenes.get(sceneId);
  const family=sceneFamilies.find(f=>f.id===scene.family);
  const district=nativeDistricts.get(sceneId);
  const modes=district?crossingModes(district):new Set(family.modes);
  if(crossingEncounters.includes(scenario.encounter)&&!modes.has(scenario.encounter))return [];
  let [domain,look]=socialWeatherCycle[(i+j)%socialWeatherCycle.length];
  if (scene.family==='nightmarket') {
    const nmLooks=[['night','rainy-night'],['outdoor','dry-night'],['outdoor','blue-hour'],['outdoor','golden-hour'],['wet','after-rain']];
    [domain,look]=nmLooks[(i+j)%nmLooks.length];
  }
  if (scenario.encounter==='night-glare') {
    const ngLooks=[['night','rainy-night'],['fog','morning-mist'],['outdoor','dry-night'],['storm-night','rainy-night']];
    [domain,look]=ngLooks[(i+j)%ngLooks.length];
  }
  if (scene.family==='native'&&domain==='blizzard') [domain,look]=['wet','after-rain'];
  // Keep stop-resume dry outdoor so pause-and-resume timing tests remain deterministic.
  if (scenario.encounter==='stop-resume') [domain,look]=['outdoor','golden-hour'];
  return [{id:sceneId+'-s'+pad(i+1),sceneId,sceneName:scene.name,split:scene.split,
    name:scenario.name,scenario:scenario.id,difficulty:'social',routeIndex:(i*3+routeSlot)%20,
    look,seed:(9071981+j*77171+i*196613)>>>0,domain}];
}));

// Assign realistic difficulty tier, guidance realism (precise / coarse / waypoint-only),
// clutter tier, and task category across all candidate episodes, then stratify into a
// clean, leakage-free 500-episode benchmark (260 train / 90 validation / 150 test).
function enrichCandidate(ep, idx) {
  const sc=scenarioById.get(ep.scenario);
  const isSocial=!!sc?.social;
  const isExtreme=ep.difficulty==='extreme'||['downpour','whiteout','zero-visibility','crowd-surge','gridlock','storm-rush'].includes(ep.scenario);
  const isUnderstanding=['social-jaywalk-trap','social-sidewalk-detour','social-mixed-rush','social-night-glare',
    'social-occlusion','social-chat-circle','social-hesitate-uturn','social-bottleneck'].includes(ep.scenario);
  let difficulty;
  if (isExtreme) difficulty='extreme';
  else if (isUnderstanding || ep.routeTier==='extended' || ['commute','rush','staggered','night','wet'].includes(ep.scenario) && (idx%3!==0)) difficulty='hard';
  else if (isSocial || ['courier','slow','deadline','commute','rush'].includes(ep.scenario)) difficulty='medium';
  else difficulty=(idx%3===0)?'easy':'medium';

  // Fair Evaluation Protocol Track distribution:
  //   ~45% Track A (waypoint-only / Macro Legal Point-Goal, primary fair & real-robot track)
  //   ~35% Track B (coarse / Map-Conditioned BEV corridor + instruction)
  //   ~20% Track C (precise / Reference-Path Social & Rule Control)
  let guidanceLevel;
  if (ep.scenario==='social-jaywalk-trap') guidanceLevel=(idx%2===0)?'waypoint-only':'coarse';
  else if (difficulty==='easy') guidanceLevel=(idx%3===0)?'waypoint-only':'precise';
  else if (difficulty==='medium') {
    const r=(ep.seed>>>4)%10;
    guidanceLevel=r<2?'precise':r<6?'coarse':'waypoint-only';
  } else if (difficulty==='hard') {
    const r=(ep.seed>>>4)%10;
    guidanceLevel=r<1?'precise':r<5?'coarse':'waypoint-only';
  } else {
    const r=(ep.seed>>>4)%10;
    guidanceLevel=r<4?'coarse':'waypoint-only';
  }

  const evalTrack = guidanceLevel==='waypoint-only' ? 'track-a' : guidanceLevel==='coarse' ? 'track-b' : 'track-c';
  const clutterLevel=difficulty==='easy'?'clean':(difficulty==='medium'&&(ep.seed%2===0))?'moderate':'cluttered';
  const category=isExtreme?'challenge':isUnderstanding?'understanding':isSocial?'social':'standard';
  return { ...ep, difficulty, guidanceLevel, evalTrack, clutterLevel, category };
}

function buildCuratedBenchmark() {
  const allCandidates=[...socialCatalog,...challengeCatalog,...episodeCatalog].map(enrichCandidate);
  // Test = exact 500 high-diversity episodes; Validation = 300; Train = 2,000 richly stratified episodes!
  const targets={ train:2000, validation:300, test:500 };
  const pinnedIds=new Set([
    'native-01-s01','native-01-s10','native-02-e02','native-04-s08','native-05-s01',
    'boulevard-01-s01','boulevard-01-s09','boulevard-01-e02','market-09-s15','school-08-s03',
  ]);
  const selected=[];
  for (const split of ['train','validation','test']) {
    const target=targets[split];
    const pool=allCandidates.filter(e=>e.split===split);
    const chosen=[];
    const usedIds=new Set();
    const famCount=new Map(), lookCount=new Map(), diffCount=new Map(), guidCount=new Map(), scenCount=new Map(), sceneCount=new Map();
    const bump=ep=>{
      chosen.push(ep);
      usedIds.add(ep.id);
      const sc=scenes.get(ep.sceneId);
      const fam=sc?.family??'other';
      famCount.set(fam,(famCount.get(fam)??0)+1);
      lookCount.set(ep.look,(lookCount.get(ep.look)??0)+1);
      diffCount.set(ep.difficulty,(diffCount.get(ep.difficulty)??0)+1);
      guidCount.set(ep.guidanceLevel,(guidCount.get(ep.guidanceLevel)??0)+1);
      scenCount.set(ep.scenario,(scenCount.get(ep.scenario)??0)+1);
      sceneCount.set(ep.sceneId,(sceneCount.get(ep.sceneId)??0)+1);
    };
    // 1. Keep pinned iconic episodes first
    for (const ep of pool) {
      if (pinnedIds.has(ep.id)&&!usedIds.has(ep.id)&&chosen.length<target) bump(ep);
    }
    // Desired split ratios: difficulty (easy 15%, medium 35%, hard 35%, extreme 15%),
    // Fair Track protocol: Track A (waypoint-only) 45%, Track B (coarse) 35%, Track C (precise) 20%
    const diffTarget={ easy:target*.15, medium:target*.35, hard:target*.35, extreme:target*.15 };
    const guidTarget={ 'waypoint-only':target*.45, coarse:target*.35, precise:target*.20 };
    const nativeCap=split==='train'?pool.filter(e=>e.sceneId.startsWith('native-')).length:Math.round(target*0.30);
    // 2. Greedy max-diversity stratified selection
    while (chosen.length<target) {
      let best=null, bestScore=-Infinity;
      const curNative=famCount.get('native')??0;
      for (const ep of pool) {
        if (usedIds.has(ep.id)) continue;
        const sc=scenes.get(ep.sceneId);
        const fam=sc?.family??'other';
        if (fam==='native'&&curNative>=nativeCap) continue;
        const fN=famCount.get(fam)??0;
        const lN=lookCount.get(ep.look)??0;
        const dN=diffCount.get(ep.difficulty)??0;
        const gN=guidCount.get(ep.guidanceLevel)??0;
        const sN=scenCount.get(ep.scenario)??0;
        const scN=sceneCount.get(ep.sceneId)??0;
        let score=0;
        // Prioritize underrepresented families, looks, scenarios, scenes
        score += 28 / (1 + fN * 0.25);
        score += 18 / (1 + lN * 0.15);
        score += 24 / (1 + sN * 0.35);
        score += 12 / (1 + scN * 0.35);
        // Pull toward target difficulty & guidance distributions (normalized by target size)
        score += Math.max(-14, ((diffTarget[ep.difficulty] - dN) / Math.max(1, target)) * 120);
        score += Math.max(-14, ((guidTarget[ep.guidanceLevel] - gN) / Math.max(1, target)) * 120);
        // Boost social, understanding, challenge & extended routes
        if (ep.category==='understanding') score += 8;
        else if (ep.category==='social') score += 5;
        else if (ep.category==='challenge') score += 4;
        if (ep.routeTier==='extended') score += 6;
        if (fam==='native'&&curNative<nativeCap) score += 10;
        // Deterministic tiny tie-breaker
        score += ((ep.seed & 0xff) / 255.0) * 0.25;
        if (score>bestScore) { bestScore=score; best=ep; }
      }
      if (!best) break;
      bump(best);
    }
    selected.push(...chosen);
  }
  return selected;
}

export const benchmarkCatalog=buildCuratedBenchmark();
const allLegacy=[...episodeCatalog,...challengeCatalog,...socialCatalog].map(enrichCandidate);
const episodes=new Map([
  ...allLegacy.map(episode=>[episode.id,episode]),
  ...benchmarkCatalog.map(episode=>[episode.id,episode]),
]);
export const findScene=id=>scenes.get(id);
export const findEpisode=id=>episodes.get(id);
