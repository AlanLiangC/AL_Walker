// Generate long native missions from the same navigation data used by the simulator.
import { writeFileSync } from 'node:fs';
import { contains, distance } from '../../src/math.mjs';
import { makeRoute } from '../../src/navigation.mjs';
import { sceneCatalog } from '../../src/scene-families.mjs';
import { getUrbanScene } from '../../src/urban-scene.mjs';

const count = 8;
const validationInterval = .04;
const cell = ([x,z], size) => `${Math.floor(x/size)},${Math.floor(z/size)}`;
const pair = (a,b) => [a,b].sort((x,y)=>x-y).join(':');

function makeMissions(layout) {
  const points = layout.nodes.map(({x,z}) => [x,z]);
  const { bounds, crossings, native } = layout;
  const campus = native.routeHeightStep!==undefined;
  const minimumLength = campus ? 80 : 95;
  const radius = campus ? .46 : .50;
  const crossingAt = p => crossings.find(c => contains(c,...p));
  const inside = ([x,z]) => x>=bounds.x1+.6 && x<=bounds.x2-.6 && z>=bounds.z1+.6 && z<=bounds.z2-.6;
  const heightStep = native.routeHeightStep??.25;
  const elevationCap = native.streetElevationCap??Infinity;
  const segmentCache = new WeakMap();

  function sampleSegment(a,b,interval=.15) {
    const marks = new Set();
    let lastHeight;
    const length = distance(a,b);
    const samples = Math.max(1,Math.ceil(length/interval));
    const side = length ? [(a[1]-b[1])/length,(b[0]-a[0])/length] : [0,0];
    for (let i=0;i<=samples;i++) {
      const p = a.map((v,j)=>v+(b[j]-v)*i/samples);
      if (!inside(p)||!layout.traversable(...p,.46)||(radius>.46&&!layout.traversable(...p,radius))) return null;
      const crossing = crossingAt(p);
      if (!crossing&&layout.roadAt(...p)) return null;
      // Keep a small lateral margin at the edge of a marked crossing.
      if (crossing&&[-.12,.12].some(offset=>{
        const q=p.map((v,j)=>v+side[j]*offset);
        return layout.roadAt(...q)&&!crossingAt(q);
      })) return null;
      const y = layout.surfaceAt(...p);
      if (y>elevationCap || (lastHeight!==undefined && Math.abs(y-lastHeight)>heightStep)) return null;
      lastHeight = y;
      if (crossing) marks.add(crossing.id);
    }
    return [...marks];
  }

  function segment(a,b) {
    let indexed = segmentCache.get(a);
    if (!indexed) segmentCache.set(a,indexed=new WeakMap());
    if (!indexed.has(b)) indexed.set(b,sampleSegment(a,b));
    return indexed.get(b);
  }

  const links = points.map(()=>[]);
  for (const {from,to,portal} of layout.edges) {
    const first = segment(points[from],portal);
    const second = first && segment(portal,points[to]);
    if (!second) continue;
    const length = distance(points[from],portal)+distance(portal,points[to]);
    links[from].push({to,portal,length});
    links[to].push({to:from,portal,length});
  }

  const endpointCells = new Set();
  const endpoints = points.flatMap((p,i)=>{
    const key = cell(p,campus?7:12);
    if (!links[i].length || endpointCells.has(key) || crossingAt(p) || layout.roadAt(...p) ||
        !layout.traversable(...p,campus?.50:.68)) return [];
    endpointCells.add(key);
    return [i];
  });
  const pairs = new Set(layout.routes.map(r=>pair(r.start,r.goal)));
  const candidates = [];
  for (const start of endpoints) {
    const meters = new Float64Array(points.length).fill(Infinity);
    const prev = [];
    const frontier = new Set([start]);
    meters[start] = 0;
    while (frontier.size) {
      let at;
      for (const node of frontier) if (at===undefined||meters[node]<meters[at]) at=node;
      frontier.delete(at);
      for (const edge of links[at]) {
        const total = meters[at]+edge.length;
        if (total>=meters[edge.to]||total>310) continue;
        meters[edge.to]=total;
        prev[edge.to]={from:at,portal:edge.portal};
        frontier.add(edge.to);
      }
    }

    const goals = endpoints.filter(end=>Number.isFinite(meters[end]) && meters[end]>=minimumLength &&
      distance(points[start],points[end])>=(campus?34:50) && !pairs.has(pair(start,end)))
      .sort((a,b)=>meters[b]-meters[a]);
    for (const goal of [goals[0], goals[Math.floor(goals.length/3)], goals[Math.floor(goals.length*2/3)]]) {
      if (goal===undefined||pairs.has(pair(start,goal))) continue;
      pairs.add(pair(start,goal));
      const raw = [points[goal]];
      for (let at=goal;at!==start;) {
        const {from,portal}=prev[at];
        raw.push(portal,points[from]);
        at=from;
      }
      raw.reverse();
      const shortened = [raw[0]], crossed = new Set();
      for (let i=0;i<raw.length-1;) {
        let j=i+1, marks;
        for (let far=Math.min(i+28,raw.length-1);far>i;far--) {
          if (distance(raw[i],raw[far])<.08) continue;
          marks=segment(raw[i],raw[far]);
          if (marks) { j=far; break; }
        }
        if (!marks) break;
        for (const id of marks) crossed.add(id);
        shortened.push(raw[j]);
        i=j;
      }
      if (shortened.at(-1)!==points[goal]) continue;
      const route=makeRoute(shortened);
      if (route.total<minimumLength||route.turns.length<3) continue;

      const checkpoints = [];
      const targetCount = Math.min(4,Math.floor(route.total/39));
      let last=0;
      for (let checkpoint=1;checkpoint<=targetCount;checkpoint++) {
        const wanted=route.total*checkpoint/(targetCount+1);
        const options=route.segments.flatMap(({from,to,length,start})=>[.2,.4,.6,.8].map(t=>({
          along:start+length*t, point:from.map((v,j)=>v+(to[j]-v)*t),
        }))).filter(c=>c.along>last+19 && c.along<route.total-17 &&
          !crossingAt(c.point) && !layout.roadAt(...c.point));
        options.sort((a,b)=>Math.abs(a.along-wanted)-Math.abs(b.along-wanted));
        if (options.length) {
          const {along,point}=options[0];
          checkpoints.push({point,along});
          last=along;
        }
      }
      if (checkpoints.length<2) continue;
      const cells = new Set();
      for (const {from,to,length} of route.segments) {
        const samples=Math.ceil(length/4);
        for (let i=0;i<=samples;i++) cells.add(cell(from.map((v,j)=>v+(to[j]-v)*i/samples),8));
      }
      candidates.push({start,goal,points:shortened,crossings:[...crossed],length:route.total,
        turns:route.turns.length,checkpoints,cells});
    }
  }

  const missions = [];
  const overlap=(a,b)=>[...a].filter(x=>b.has(x)).length/(new Set([...a,...b]).size);
  while (missions.length<count) {
    const i=missions.length;
    const ranked = candidates.map(r=>({r,score:r.length*(i%2?.9:.3)+Math.min(r.turns,12)*5+
      r.crossings.length*(i%2?10:21)-160*Math.max(0,...missions.map(m=>overlap(m.cells,r.cells)))}))
      .sort((a,b)=>b.score-a.score);
    if (!ranked.length) throw Error(`${layout.id} only has ${missions.length} valid extended routes`);
    for (const {r} of ranked) {
      candidates.splice(candidates.indexOf(r),1);
      const crossings = new Set();
      const valid=makeRoute(r.points).segments.every(({from,to})=>{
        const marks=sampleSegment(from,to,validationInterval);
        if (!marks) return false;
        for (const id of marks) crossings.add(id);
        return true;
      });
      if (valid) {
        missions.push({...r,crossings:[...crossings]});
        break;
      }
    }
  }
  return missions.map(({cells, ...route})=>route);
}

const selected=process.argv[2];
const catalog=Object.fromEntries(sceneCatalog.filter(s=>s.family==='native'&&(!selected||s.id===selected)).map(({id})=>{
  const routes = makeMissions(getUrbanScene(id));
  console.log(id, routes.map(r=>[Math.round(r.length),r.turns,r.crossings.length]));
  return [id,routes];
}));
if (!selected) writeFileSync(new URL('../../src/native-extended-routes.mjs',import.meta.url),
  '// Generated by tools/visual/generate-native-extended.mjs.\nexport default '+JSON.stringify(catalog)+';\n');
