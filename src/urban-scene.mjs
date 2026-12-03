import { box } from './city.mjs';
import { authoredStreet } from './authored-street.mjs';
import { clamp, distance, heading, randomSource, wrap } from './math.mjs';
import { findScene, nativeDistricts, sceneFamilies, sceneVariants } from './scene-families.mjs';
import { designUrbanBlocks } from './urban-design.mjs';
import { nativeStreet } from './native-city-scene.mjs';

const cols=5,rows=4;
const types={
  signal:{ name:'信控斑马线', speed:1.25 },
  yield:{ name:'无灯礼让横道', speed:1.10 },
  stop:{ name:'停牌横道', speed:1.12 },
  guard:{ name:'学区护学横道', speed:1.05 },
};
const facilityNames={ commercial:'街区商铺',school:'教学楼',transit:'候车站',works:'作业场',
  park:'绿地步道',water:'亲水平台',market:'市集广场',clinic:'门诊入口' };
const zoneNames={
  school:['学区慢行',1.0],transit:['换乘候车区',1.1],clinic:['门诊落客区',1.08],
  crowd:['市集慢行',.95],nightmarket:['夜市慢行区',.90],plaza:['商业广场步行区',1.05],
  shared:['共享步行区',1.12],loading:['装卸通道',1.15],
  park:['公园步道',1.25],
};

const cache=new Map();
const id=(i,j)=>j*cols+i;
const rect=(x,z,w,d)=>box(x-w/2,z-d/2,x+w/2,z+d/2);

function baseGrid(family,variant,rand) {
  const presets={
    oldtown:[[-47,-24,-2,22,47],[-37,-12,11,37]],
    market:[[-48,-24,0,23,48],[-38,-13,12,38]],
    nightmarket:[[-46,-23,0,23,46],[-36,-12,12,36]],
    plaza:[[-55,-28,0,28,55],[-43,-15,15,43]],
    boulevard:[[-54,-28,0,28,54],[-42,-14,14,42]],
    office:[[-54,-27,1,28,54],[-42,-14,14,42]],
    transit:[[-53,-27,0,27,53],[-41,-14,13,41]],
    park:[[-52,-25,2,27,52],[-40,-13,14,40]],
    waterfront:[[-52,-25,1,27,52],[-40,-13,13,40]],
    campus:[[-51,-25,1,26,51],[-40,-13,13,40]],
  };
  const [baseX,baseZ]=presets[family.id]??[[-50,-25,0,26,50],[-39,-13,13,39]];
  const stretch=(arr,s)=>{
    const out=arr.map(v=>v*s+(rand()-.5)*3.4);
    for (let i=1;i<out.length;i++) if (out[i]-out[i-1]<19.5) out[i]=out[i-1]+19.5;
    return out;
  };
  return [stretch(baseX,variant.stretch[0]),stretch(baseZ,variant.stretch[1])];
}

function buildRoads(family,xs,zs,bounds,index) {
  const roads=[];
  const baseWidth=family.edge==='narrow' ? 4.9 : family.edge==='bike' ? 7.2 : 6.4;
  const arterial=['boulevard','office','transit','clinic'].includes(family.id);
  for (const [axis,dividers,cuts] of [['h',family.h,zs],['v',family.v,xs]]) {
    for (const [order,original] of dividers.entries()) {
      const k=(original+(index===2||index===6 ? 1 : 0))%(cuts.length-1);
      if (roads.some(r=>r.axis===axis&&r.divider===k)) continue;
      const blockSpan=cuts[k+1]-cuts[k];
      const center=(cuts[k]+cuts[k+1])/2;
      const hasMedian=arterial&&order===0&&blockSpan>=22.5;
      const span=hasMedian ? clamp(7.8+.18*(index%4),7.8,8.4) : baseWidth*(.94+.035*(index%5));
      const area=axis==='h'?box(bounds.x1,center-span/2,bounds.x2,center+span/2)
        : box(center-span/2,bounds.z1,center+span/2,bounds.z2);
      const bike=family.edge==='bike'||['boulevard','office','waterfront'].includes(family.id)
        ||(['transit','school','clinic','park'].includes(family.id)&&(order===0||index%2===0));
      const side=k%2===0?1:-1;
      const edge=center+side*span/2;
      const cycle=bike ? (axis==='h' ? box(bounds.x1,Math.min(edge,edge+side*1.42),bounds.x2,Math.max(edge,edge+side*1.42))
        : box(Math.min(edge,edge+side*1.42),bounds.z1,Math.max(edge,edge+side*1.42),bounds.z2)) : null;
      roads.push({ ...area,id:axis+k,axis,divider:k,center,width:span,medianWidth:hasMedian?1.05:0,cycle,bays:[],
        name:(axis==='h'?'东西向':'南北向')+(hasMedian?'中央分隔主干道':family.edge==='narrow'?'支巷':'道路') });
    }
  }
  // Place recessed curbside bus bays & delivery-van bays on the non-cycle side of straight road stretches.
  for (const road of roads) {
    const alongX=road.axis==='h';
    const cuts=alongX?xs:zs;
    const crossRoads=roads.filter(r=>r.axis!==road.axis);
    const baySide=road.divider%2===0?-1:1; // opposite of cycle lane side
    const curb=road.center+baySide*(road.width/2);
    const depth=2.30;
    const bayLen=5.6;
    for (let i=0;i<cuts.length-1;i++) {
      if ((i+road.divider+index)%2!==0) continue;
      const span=cuts[i+1]-cuts[i];
      if (span<19) continue;
      const mid=(cuts[i]+cuts[i+1])/2;
      if (crossRoads.some(r=>Math.abs(r.center-mid)<r.width/2+bayLen/2+3.6)) continue;
      const near=curb+baySide*.16, far=near+baySide*depth;
      const area=alongX
        ? box(mid-bayLen/2,Math.min(near,far),mid+bayLen/2,Math.max(near,far))
        : box(Math.min(near,far),mid-bayLen/2,Math.max(near,far),mid+bayLen/2);
      const busLike=family.facility==='transit'||family.id==='clinic'||family.id==='school'
        ||(family.id==='boulevard'&&(i+index)%2===0);
      road.bays.push({...area,kind:busLike?'bus':'loading',side:baySide});
    }
  }
  return roads;
}

function crosswalk(road,position,mode,key) {
  const lane=road.cycle;
  const area=road.axis==='h'
    ? box(position-1.68,lane?Math.min(lane.z1,road.z1):road.z1,position+1.68,lane?Math.max(lane.z2,road.z2):road.z2)
    : box(lane?Math.min(lane.x1,road.x1):road.x1,position-1.68,lane?Math.max(lane.x2,road.x2):road.x2,position+1.68);
  return { ...area,id:key,road:road.id,mode,phase:(Math.floor(position+100)*7+road.divider*5)%13,
    ...types[mode] };
}

function buildMedians(roads,crossings,bounds) {
  const medians=[];
  for (const road of roads) {
    if (!road.medianWidth) continue;
    const alongX=road.axis==='h';
    const half=road.medianWidth/2;
    const start=alongX?bounds.x1+2:bounds.z1+2;
    const end=alongX?bounds.x2-2:bounds.z2-2;
    const roadCrossings=crossings.filter(c=>c.road===road.id);
    const gaps=[
      ...roadCrossings.map(c=>[alongX?c.x1-2.6:c.z1-2.6,alongX?c.x2+2.6:c.z2+2.6]),
      ...roads.filter(r=>r.axis!==road.axis).map(r=>[r.center-r.width/2-2.6,r.center+r.width/2+2.6]),
    ].sort((a,b)=>a[0]-b[0]);
    for (const c of roadCrossings) {
      const a=alongX?c.x1+.2:c.z1+.2, b=alongX?c.x2-.2:c.z2-.2;
      const area=alongX?box(a,road.center-half,b,road.center+half)
        :box(road.center-half,a,road.center+half,b);
      medians.push({...area,road:road.id,axis:road.axis,island:true});
    }
    let cursor=start;
    for (const [lo,hi] of gaps) {
      if (lo-cursor>=3.2) {
        const area=alongX?box(cursor,road.center-half,lo,road.center+half)
          :box(road.center-half,cursor,road.center+half,lo);
        medians.push({...area,road:road.id,axis:road.axis,island:false});
      }
      cursor=Math.max(cursor,hi);
    }
    if (end-cursor>=3.2) {
      const area=alongX?box(cursor,road.center-half,end,road.center+half)
        :box(road.center-half,cursor,road.center+half,end);
      medians.push({...area,road:road.id,axis:road.axis,island:false});
    }
  }
  return medians;
}

function isConnected(nodeCount,edges) {
  const adj=Array.from({length:nodeCount},()=>[]);
  for (const e of edges) { adj[e.from].push(e.to); adj[e.to].push(e.from); }
  const seen=new Set([0]),queue=[0];
  while (queue.length) {
    const cur=queue.shift();
    for (const next of adj[cur]) if (!seen.has(next)) { seen.add(next); queue.push(next); }
  }
  return seen.size===nodeCount;
}

function network(family,variant,xs,zs,roads,bounds,scene) {
  const nodes=zs.flatMap((z,j)=>xs.map((x,i)=>({ index:id(i,j),x,z })));
  const edgeMap=new Map();
  const crossings=[],barriers=[],restricted=[],plazas=[];
  const num=scene.variant-1;
  const blockedKeys=new Set(variant.blocked);
  if (family.edge==='works') blockedKeys.add('v4-1');
  if (family.edge==='shared'&&num%2===0) blockedKeys.add('h3-1');

  const edgeKey=(from,to)=>from<to?from+':'+to:to+':'+from;
  const addEdge=(fromIndex,toIndex,crossing=null,extra={})=>{
    const a=nodes[fromIndex],b=nodes[toIndex];
    // Guarantee a.x <= b.x && a.z <= b.z so urban-geometry draws clean quads.
    const [from,to]=(a.x<b.x||(a.x===b.x&&a.z<=b.z))?[fromIndex,toIndex]:[toIndex,fromIndex];
    const p=nodes[from],q=nodes[to];
    const mode=crossing?.mode;
    const cost=Math.hypot(p.x-q.x,p.z-q.z)+(crossing?(mode==='signal'?9:mode==='guard'?10:4):0);
    edgeMap.set(edgeKey(from,to),{ ...extra,from,to,crossing,cost });
  };

  const pendingBlocks=[];
  function connect(i,j,direction) {
    const h=direction==='h';
    const a=nodes[id(i,j)],b=nodes[id(i+Number(h),j+Number(!h))];
    const road=roads.find(r=>h ? r.axis==='v'&&r.divider===i : r.axis==='h'&&r.divider===j);
    const key=direction+i+'-'+j;
    if (blockedKeys.has(key)) {
      pendingBlocks.push({i,j,direction,h,a,b,road,key});
      return;
    }
    const mode=road && family.modes[(i+j+num+(variant.crossing==='alternate'?j:0))%family.modes.length];
    const crossing=road ? crosswalk(road,h?a.z:a.x,mode,key) : null;
    if (crossing) crossings.push(crossing);
    addEdge(a.index,b.index,crossing);
  }

  for (let j=0;j<rows;j++) for (let i=0;i<cols;i++) {
    if (i+1<cols) connect(i,j,'h');
    if (j+1<rows) connect(i,j,'v');
  }

  // Ensure every base node stays reachable; unblock a barrier if needed, otherwise place it.
  for (const item of pendingBlocks) {
    if (!isConnected(nodes.length,[...edgeMap.values()])) {
      const mode=item.road && family.modes[(item.i+item.j+num)%family.modes.length];
      const crossing=item.road ? crosswalk(item.road,item.h?item.a.z:item.a.x,mode,item.key) : null;
      if (crossing) crossings.push(crossing);
      addEdge(item.a.index,item.b.index,crossing);
      continue;
    }
    const {h,a,b,road}=item;
    const x=h ? (road?road.x1-2.1:(a.x+b.x)/2) : a.x;
    const z=h ? a.z : (road?road.z1-2.1:(a.z+b.z)/2);
    barriers.push({ ...rect(x,z,h?.48:4.3,h?4.3:.48),kind:'barrier',height:1.17,color:'#bc7849' });
    if (family.edge==='works'||family.edge==='loading'||barriers.length===1) {
      restricted.push({ ...rect(x,z,h?3.4:5.2,h?5.2:3.4),kind:family.edge==='loading'?'loading-zone':'work-zone' });
    }
  }

  // Carve mid-block pocket plazas & orthogonal alleyway shortcuts in road-free blocks!
  // Every new edge is strictly axis-aligned (a.x === b.x || a.z === b.z) with a.x <= b.x && a.z <= b.z.
  const splitNodes=new Map();
  const splitPerimeterEdge=(uIdx,vIdx,midX,midZ)=>{
    const k=edgeKey(uIdx,vIdx);
    const existing=edgeMap.get(k);
    if (!existing||existing.crossing) return null;
    const splitKey=Math.round(midX*100)+','+Math.round(midZ*100);
    if (splitNodes.has(splitKey)) return splitNodes.get(splitKey);
    const node={ index:nodes.length,x:midX,z:midZ,midblock:true };
    nodes.push(node);
    splitNodes.set(splitKey,node);
    edgeMap.delete(k);
    const meta={ ...(existing.alley?{alley:true}:{}),...(existing.plaza?{plaza:true}:{}) };
    addEdge(uIdx,node.index,null,meta);
    addEdge(node.index,vIdx,null,meta);
    return node;
  };

  const roadFreeBlocks=[];
  for (let j=0;j<rows-1;j++) for (let i=0;i<cols-1;i++) {
    const hasRoad=roads.some(r=>(r.axis==='v'&&r.divider===i)||(r.axis==='h'&&r.divider===j));
    if (!hasRoad) roadFreeBlocks.push([i,j]);
  }
  const targetFeatures=Math.min(roadFreeBlocks.length,['market','oldtown','campus','park'].includes(family.id)?4:3);
  const offset=(scene.seed+scene.variant)%Math.max(1,roadFreeBlocks.length);
  for (let n=0;n<targetFeatures;n++) {
    const [i,j]=roadFreeBlocks[(offset+n*2)%roadFreeBlocks.length];
    const x1=xs[i],x2=xs[i+1],z1=zs[j],z2=zs[j+1];
    const mx=(x1+x2)/2, mz=(z1+z2)/2;
    const tl=id(i,j), tr=id(i+1,j), bl=id(i,j+1), br=id(i+1,j+1);
    const topOk=edgeMap.has(edgeKey(tl,tr))&&!edgeMap.get(edgeKey(tl,tr)).crossing;
    const botOk=edgeMap.has(edgeKey(bl,br))&&!edgeMap.get(edgeKey(bl,br)).crossing;
    const leftOk=edgeMap.has(edgeKey(tl,bl))&&!edgeMap.get(edgeKey(tl,bl)).crossing;
    const rightOk=edgeMap.has(edgeKey(tr,br))&&!edgeMap.get(edgeKey(tr,br)).crossing;
    const makePlaza=n%2===0||family.facility==='market'||family.facility==='park'||family.id==='campus';
    if (makePlaza&&(topOk||botOk)&&(leftOk||rightOk)) {
      const insetX=Math.min(4.2,(x2-x1)*.22), insetZ=Math.min(4.2,(z2-z1)*.22);
      const area=box(x1+insetX,z1+insetZ,x2-insetX,z2-insetZ);
      plazas.push({...area,surface:family.surface==='brick'?'brick':'paving',block:j*(cols-1)+i});
      const center={ index:nodes.length,x:mx,z:mz,plaza:true };
      nodes.push(center);
      const anchors=[];
      if (topOk) anchors.push(splitPerimeterEdge(tl,tr,mx,z1));
      if (botOk) anchors.push(splitPerimeterEdge(bl,br,mx,z2));
      if (leftOk) anchors.push(splitPerimeterEdge(tl,bl,x1,mz));
      if (rightOk) anchors.push(splitPerimeterEdge(tr,br,x2,mz));
      for (const anchor of anchors.filter(Boolean)) addEdge(anchor.index,center.index,null,{plaza:true});
    } else if (topOk&&botOk) {
      const a=splitPerimeterEdge(tl,tr,mx,z1);
      const b=splitPerimeterEdge(bl,br,mx,z2);
      if (a&&b) addEdge(a.index,b.index,null,{alley:true});
    } else if (leftOk&&rightOk) {
      const a=splitPerimeterEdge(tl,bl,x1,mz);
      const b=splitPerimeterEdge(tr,br,x2,mz);
      if (a&&b) addEdge(a.index,b.index,null,{alley:true});
    }
  }

  const edges=[...edgeMap.values()];
  const medians=buildMedians(roads,crossings,bounds);
  return { nodes,edges,crossings,barriers,restricted,plazas,medians };
}

function shortestTable(nodes,edges) {
  const n=nodes.length;
  const links=nodes.map(()=>[]);
  for (const edge of edges) {
    links[edge.from].push({ node:edge.to,edge });
    links[edge.to].push({ node:edge.from,edge });
  }
  const tables=new Array(n);
  for (let s=0;s<n;s++) {
    const dist=new Float64Array(n).fill(Infinity);
    const prev=new Array(n).fill(null);
    const visited=new Uint8Array(n);
    dist[s]=0;
    for (let step=0;step<n;step++) {
      let cur=-1,best=Infinity;
      for (let u=0;u<n;u++) if (!visited[u]&&dist[u]<best) { best=dist[u]; cur=u; }
      if (cur<0) break;
      visited[cur]=1;
      for (const {node:v,edge} of links[cur]) {
        const nd=dist[cur]+edge.cost;
        if (nd<dist[v]) { dist[v]=nd; prev[v]={ from:cur,edge }; }
      }
    }
    tables[s]={ dist,prev };
  }
  return tables;
}

function traceLeg(tables,start,goal) {
  const { dist,prev }=tables[start];
  if (!Number.isFinite(dist[goal])) return null;
  const nodeIds=[],legEdges=[];
  let cur=goal;
  while (cur!==start) {
    nodeIds.push(cur);
    const step=prev[cur];
    legEdges.push(step.edge);
    cur=step.from;
  }
  nodeIds.push(start);
  nodeIds.reverse();
  legEdges.reverse();
  return { nodeIds,legEdges };
}

function buildRouteObject(nodes,nodeIds,edgeList,rand) {
  const points=nodeIds.map(idx=>[nodes[idx].x,nodes[idx].z]);
  let length=0,turns=0,hasFeature=false;
  const crossings=[],modes=new Set();
  for (let i=1;i<points.length;i++) {
    length+=distance(points[i-1],points[i]);
    const e=edgeList[i-1];
    if (e.crossing) { crossings.push(e.crossing.id); modes.add(e.crossing.mode); }
    if (e.alley||e.plaza) hasFeature=true;
    if (i>=2) {
      const turn=Math.abs(wrap(heading(points[i-1],points[i])-heading(points[i-2],points[i-1])));
      if (turn>2.6) return null; // Reject 180-degree backtracks.
      if (turn>.35) turns++;
    }
  }
  return {
    start:nodeIds[0],goal:nodeIds.at(-1),points,crossings,length,turns,
    modeCount:modes.size,modes:[...modes],hasFeature,order:rand(),
  };
}

function makeRoutes(nodes,edges,seed,isAuthored=false) {
  const rand=randomSource(seed^0x52173);
  const tables=shortestTable(nodes,edges);
  const n=nodes.length;
  const minLen=isAuthored?28:68;
  const maxLen=isAuthored?175:225;
  const byPair=new Map();

  const register=(route,tier='std')=>{
    if (!route||route.length<minLen||route.length>maxLen) return;
    const key=tier+':'+route.start+':'+route.goal;
    const prev=byPair.get(key);
    const score=r=>r.turns*8+r.crossings.length*10+r.modeCount*16+(r.hasFeature?14:0)+Math.min(r.length,165)*.10;
    if (!prev||score(route)>score(prev)) byPair.set(key,route);
  };

  // 1. Direct shortest paths (captures crisp medium-distance routes).
  for (let s=0;s<n;s++) for (let g=0;g<n;g++) {
    if (s===g) continue;
    const leg=traceLeg(tables,s,g);
    if (leg) register(buildRouteObject(nodes,leg.nodeIds,leg.legEdges,rand),'direct');
  }

  // 2. Multi-leg urban journeys (start -> via1 -> goal) & 3-leg detours (start -> via1 -> via2 -> goal).
  const mainNodes=Array.from({length:Math.min(n,20)},(_,i)=>i);
  const featureNodes=nodes.filter(nd=>nd.plaza||nd.midblock).map(nd=>nd.index);
  const viaPool=[...new Set([...featureNodes,...mainNodes.filter((_,i)=>i%2===0)])];
  for (const s of mainNodes) {
    for (const g of mainNodes) {
      if (s===g) continue;
      const startOffset=(s*7+g*13)%Math.max(1,viaPool.length);
      for (let k=0;k<Math.min(5,viaPool.length);k++) {
        const v1=viaPool[(startOffset+k)%viaPool.length];
        if (v1===s||v1===g) continue;
        const l1=traceLeg(tables,s,v1), l2=traceLeg(tables,v1,g);
        if (!l1||!l2) continue;
        const ids=[...l1.nodeIds,...l2.nodeIds.slice(1)];
        if (new Set(ids).size!==ids.length) continue;
        const route2=buildRouteObject(nodes,ids,[...l1.legEdges,...l2.legEdges],rand);
        register(route2,'via1');

        if (!isAuthored&&k===0&&route2&&route2.length<150) {
          const v2=viaPool[(startOffset+3)%viaPool.length];
          if (v2!==s&&v2!==g&&v2!==v1) {
            const l2a=traceLeg(tables,v1,v2), l3=traceLeg(tables,v2,g);
            if (l2a&&l3) {
              const ids3=[...l1.nodeIds,...l2a.nodeIds.slice(1),...l3.nodeIds.slice(1)];
              if (new Set(ids3).size===ids3.length) {
                register(buildRouteObject(nodes,ids3,[...l1.legEdges,...l2a.legEdges,...l3.legEdges],rand),'via2');
              }
            }
          }
        }
      }
    }
  }

  let all=[...byPair.values()];
  if (all.length<20) {
    for (let s=0;s<n;s++) for (let g=0;g<n;g++) {
      if (s===g) continue;
      const leg=traceLeg(tables,s,g);
      if (!leg) continue;
      const r=buildRouteObject(nodes,leg.nodeIds,leg.legEdges,rand);
      if (r&&r.length>=16) all.push(r);
    }
  }

  const routes=[];
  const usedPairs=new Set(),starts=new Map(),goals=new Map();
  const pickFrom=(pool,scorer)=>{
    const available=pool.filter(r=>!usedPairs.has(r.start+':'+r.goal));
    if (!available.length) return false;
    const best=available.reduce((a,b)=>{
      const qa=scorer(a)-((starts.get(a.start)??0)*18+(goals.get(a.goal)??0)*18)+a.order*5;
      const qb=scorer(b)-((starts.get(b.start)??0)*18+(goals.get(b.goal)??0)*18)+b.order*5;
      return qb>qa?b:a;
    });
    usedPairs.add(best.start+':'+best.goal);
    starts.set(best.start,(starts.get(best.start)??0)+1);
    goals.set(best.goal,(goals.get(best.goal)??0)+1);
    routes.push({
      start:best.start,goal:best.goal,points:best.points,crossings:best.crossings,length:best.length,
    });
    return true;
  };

  const multiTurn=all.filter(r=>r.turns>=2);
  const preferred=multiTurn.length>=20?multiTurn:all;

  // Step A: guarantee coverage of every crossing mode present in the scene (at least 3 routes per mode).
  const sceneModes=[...new Set(edges.filter(e=>e.crossing).map(e=>e.crossing.mode))];
  for (const mode of sceneModes) {
    const modePool=preferred.filter(r=>r.modes.includes(mode)&&r.length>=85&&r.length<=175);
    const fallback=preferred.filter(r=>r.modes.includes(mode));
    for (let c=0;c<3&&routes.length<20;c++) {
      if (!pickFrom(modePool,r=>r.modeCount*24+r.crossings.length*11+Math.min(r.turns,4)*8+(r.hasFeature?12:0))) {
        pickFrom(fallback,r=>r.modeCount*24+r.crossings.length*11+Math.min(r.turns,4)*8);
      }
    }
  }

  // Step B: stratify remaining slots across varied distances (medium 75-115m, standard 115-155m, marathon 155-215m)
  // and varied urban journey types (plaza/alley detours, mixed crossings, multi-turn corridors).
  const buckets=[
    preferred.filter(r=>r.length>=75&&r.length<=115&&r.turns>=2&&r.turns<=3),
    preferred.filter(r=>r.hasFeature&&r.length>=85&&r.length<=145&&r.turns>=2),
    preferred.filter(r=>r.crossings.length>=2&&r.length>=115&&r.length<=160&&r.turns>=3),
    preferred.filter(r=>r.length>=155&&r.length<=215&&r.turns>=4),
    preferred.filter(r=>r.turns>=2&&r.length>=95&&r.length<=150),
    preferred,
    all,
  ];
  let guard=0;
  while (routes.length<20&&guard<200) {
    const pool=buckets[guard%buckets.length];
    pickFrom(pool,r=>r.modeCount*16+r.crossings.length*9+Math.min(r.turns,5)*7+(r.hasFeature?14:0));
    guard++;
  }
  if (routes.length!==20) throw new Error('场景缺少可达路线');
  return routes;
}

function scenery(family,scene,xs,zs,roads,bounds,graph) {
  const water=[],zones=[];
  for (const node of graph.nodes) {
    if (node.plaza) {
      zones.push({ ...rect(node.x,node.z,9.0,8.2),name:'街区步行广场',speed:1.05,kind:'plaza' });
      continue;
    }
    if (node.midblock) continue;
    if (zoneNames[family.edge]&&((node.index+scene.variant)%3!==0)) {
      const [name,speed]=zoneNames[family.edge];
      zones.push({ ...rect(node.x,node.z,9.5,8.4),name,speed,kind:family.edge });
    }
  }
  if (family.facility==='water') {
    water.push({ ...box(bounds.x1,zs.at(-1)+4.2,bounds.x2,bounds.z2),kind:'water',height:.3 });
  }
  return { buildings:[],trees:[],props:[],water,zones };
}

export function getUrbanScene(sceneId) {
  if (cache.has(sceneId)) return cache.get(sceneId);
  const scene=findScene(sceneId);
  if (!scene) throw new RangeError('未知城市场景 '+sceneId);
  const family=sceneFamilies.find(item=>item.id===scene.family);
  const variant=sceneVariants[scene.variant-1];
  if(family.native) {
    const result=nativeStreet(scene,family,variant,nativeDistricts.get(sceneId));
    cache.set(sceneId,result);return result;
  }
  if (family.authored) {
    const result=authoredStreet(scene,family,variant);
    result.routes=makeRoutes(result.nodes,result.edges,scene.seed,true);
    cache.set(sceneId,result);
    return result;
  }
  const rand=randomSource(scene.seed);
  const [xs,zs]=baseGrid(family,variant,rand);
  const bounds=box(xs[0]-8,zs[0]-8,xs.at(-1)+8,zs.at(-1)+9);
  const roads=buildRoads(family,xs,zs,bounds,scene.variant-1);
  const graph=network(family,variant,xs,zs,roads,bounds,scene);
  const detail=designUrbanBlocks(family,scene,xs,zs,roads,graph,bounds,
    scenery(family,scene,xs,zs,roads,bounds,graph));
  const routes=makeRoutes(graph.nodes,graph.edges,scene.seed,false);
  const posts=graph.crossings.flatMap(c=>{
    return roads.find(r=>r.id===c.road).axis==='h'
      ? [{x:c.x1-.45,z:c.z1-.75,crossing:c.id},{x:c.x2+.45,z:c.z2+.75,crossing:c.id}]
      : [{x:c.x1-.75,z:c.z2+.45,crossing:c.id},{x:c.x2+.75,z:c.z1-.45,crossing:c.id}];
  });
  const {buildings,trees,props,water,plazas,medians}=detail;
  const lampClear=(x,z)=>{
    const area=rect(x,z,.32,.32);
    const hits=o=>area.x1-.25<o.x2&&area.x2+.25>o.x1&&area.z1-.25<o.z2&&area.z2+.25>o.z1;
    if (roads.some(r=>hits(r)||(r.cycle&&hits(r.cycle)))||graph.crossings.some(hits)) return false;
    if (buildings.some(hits)||trees.some(hits)||props.some(hits)||water.some(hits)||graph.barriers.some(hits)) return false;
    return !graph.edges.some(e=>{
      const a=graph.nodes[e.from],b=graph.nodes[e.to];
      if (Math.abs(a.x-b.x)<1e-6) return Math.abs(x-a.x)<1.25&&z>=Math.min(a.z,b.z)-1.25&&z<=Math.max(a.z,b.z)+1.25;
      return Math.abs(z-a.z)<1.25&&x>=Math.min(a.x,b.x)-1.25&&x<=Math.max(a.x,b.x)+1.25;
    });
  };
  const lamps=graph.nodes.filter(node=>!node.plaza&&!node.midblock&&(node.index+scene.variant)%4!==0)
    .map(node=>[node.x-2.54,node.z-2.48]).filter(([x,z])=>lampClear(x,z));
  const objects=[...buildings,...trees,...props,...water,...graph.barriers,
    ...posts.map(p=>({ ...rect(p.x,p.z,.19,.19),kind:'pole',height:2.7 })),
    ...lamps.map(([x,z])=>({ ...rect(x,z,.16,.16),kind:'pole',height:4.65 }))];
  const surfaceAt=(_x,_z)=>0;
  const result={ ...scene,family,variant,bounds,roads,cycleLanes:roads.flatMap(r=>r.cycle?[r.cycle]:[]),
    ...graph,...detail,plazas,medians,posts,lamps,routes,facilityName:facilityNames[family.facility],surfaceAt,
    colliders:objects.map((item,i)=>({...item,id:'layout-'+i,y:0})),
  };
  cache.set(sceneId,result);
  if (cache.size>8) cache.delete(cache.keys().next().value);
  return result;
}
