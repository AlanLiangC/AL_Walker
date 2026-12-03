import { box } from './city.mjs';
import { clamp, randomSource } from './math.mjs';

export const urbanDesignVersion='urban-district-v4';

const rect=(x,z,w,d)=>box(x-w/2,z-d/2,x+w/2,z+d/2);
const pick=(items,rand)=>items[Math.floor(rand()*items.length)];

const palettes={
  commercial:['#b8b0a2','#b19f91','#a7aca8','#c3b6a4','#9ea6ae'],
  transit:['#a4aeb8','#b3b6b8','#99a5b1','#bab8b0'],
  clinic:['#bec4c2','#b4bcba','#c5c7c4','#adb7b8'],
  market:['#c7ac92','#be9c82','#c9b69b','#b4937a'],
  nightmarket:['#a87b64','#8c6a5d','#b88d6e','#7d5f59'],
  plaza:['#b9c0c6','#c9c3b8','#a5b2bd','#d0c8bc'],
  works:['#aba598','#9d9b94','#b5aa98','#8f9396'],
  school:['#c2a588','#b69278','#c7b39b','#a89886'],
  park:['#b8b49f','#adb5a0','#c2b8a3','#a4ae9b'],
  water:['#b3c0be','#c0bdb2','#a4b5b8','#c4b7a3'],
};

function boxesOverlap(a,b,margin=0) {
  return a.x1-margin<b.x2&&a.x2+margin>b.x1&&a.z1-margin<b.z2&&a.z2+margin>b.z1;
}

function pointToBoxDist(px,pz,b) {
  const dx=px<b.x1?b.x1-px:px>b.x2?px-b.x2:0;
  const dz=pz<b.z1?b.z1-pz:pz>b.z2?pz-b.z2:0;
  return Math.hypot(dx,dz);
}

// Exact distance from an axis-aligned segment [a,b] to an axis-aligned box.
function segmentToBoxDist(a,b,area) {
  if (Math.abs(a.x-b.x)<1e-6) {
    const x=a.x, zLo=Math.min(a.z,b.z), zHi=Math.max(a.z,b.z);
    const dx=x<area.x1?area.x1-x:x>area.x2?x-area.x2:0;
    const dz=zHi<area.z1?area.z1-zHi:zLo>area.z2?zLo-area.z2:0;
    return Math.hypot(dx,dz);
  }
  if (Math.abs(a.z-b.z)<1e-6) {
    const z=a.z, xLo=Math.min(a.x,b.x), xHi=Math.max(a.x,b.x);
    const dx=xHi<area.x1?area.x1-xHi:xLo>area.x2?xLo-area.x2:0;
    const dz=z<area.z1?area.z1-z:z>area.z2?z-area.z2:0;
    return Math.hypot(dx,dz);
  }
  // General fallback for non-orthogonal segments.
  const len=Math.hypot(b.x-a.x,b.z-a.z), steps=Math.max(1,Math.ceil(len/.4));
  let best=Infinity;
  for (let i=0;i<=steps;i++) {
    const t=i/steps;
    best=Math.min(best,pointToBoxDist(a.x+(b.x-a.x)*t,a.z+(b.z-a.z)*t,area));
  }
  return best;
}

function subtractBox(parcels,cut,minSpan=3.8) {
  return parcels.flatMap(p=>{
    if (!boxesOverlap(p,cut,0)) return [p];
    const parts=[
      {...p,x2:Math.min(p.x2,cut.x1)},
      {...p,x1:Math.max(p.x1,cut.x2)},
      {...p,x1:Math.max(p.x1,cut.x1),x2:Math.min(p.x2,cut.x2),z2:Math.min(p.z2,cut.z1)},
      {...p,x1:Math.max(p.x1,cut.x1),x2:Math.min(p.x2,cut.x2),z1:Math.max(p.z1,cut.z2)},
    ];
    return parts.filter(q=>q.x2-q.x1>=minSpan&&q.z2-q.z1>=minSpan);
  });
}

// Traffic lanes, crossings and the navigation graph remain authoritative.
// Parcels, pocket plazas, alleys, curbside bays and dense street furniture
// live strictly outside every walkway, crossing and driving corridor.
export function designUrbanBlocks(family,scene,xs,zs,roads,graph,bounds,detail) {
  const random=randomSource(scene.seed^0x6ad321);
  const { nodes,edges,crossings,barriers,restricted,plazas=[],medians=[] }=graph;
  const buildings=[];
  const trees=[];
  const props=[];
  const water=[...(detail.water??[])];
  const zones=[...(detail.zones??[])];
  const alleyEdges=edges.filter(e=>e.alley||e.plaza);

  const openFacility=['park','water'].includes(family.facility);
  const semiOpen=['school','market'].includes(family.facility)&&family.id!=='school';
  const parcelInset=family.id==='oldtown'?2.75:family.id==='market'?2.9:3.1;
  const wallPalette=palettes[family.facility]??palettes.commercial;

  // Build carved building parcels across all 12 synthetic families.
  for (let j=0;j<zs.length-1;j++) for (let i=0;i<xs.length-1;i++) {
    const blockId=j*(xs.length-1)+i;
    const x1=xs[i]+parcelInset, z1=zs[j]+parcelInset;
    const x2=xs[i+1]-parcelInset, z2=zs[j+1]-parcelInset;
    if (x2-x1<4.2||z2-z1<4.2) continue;

    // Keep open scenic quadrants in parks / waterfront / campus plazas.
    const isParkOpen=openFacility&&((i+j+scene.variant)%3!==0);
    const isWaterBasin=family.facility==='water'&&j===zs.length-2&&i%2===1;
    const isCampusOpen=family.id==='campus'&&((i+j+scene.variant)%3===1);
    if (isWaterBasin) {
      const basin=box(x1+1.5,z1+1.5,x2-1.5,z2-1.5);
      if (basin.x2-basin.x1>=4&&basin.z2-basin.z1>=4&&
        !roads.some(r=>boxesOverlap(basin,r,1.8))&&
        !alleyEdges.some(e=>segmentToBoxDist(nodes[e.from],nodes[e.to],basin)<1.8)) {
        water.push({...basin,kind:'water',height:.3});
        continue;
      }
    }
    if (isParkOpen||isCampusOpen) {
      // Leave green courtyard / lawn with grove trees instead of solid buildings.
      continue;
    }

    let parcels=[box(x1,z1,x2,z2)];
    for (const road of roads) {
      const alongX=road.axis==='h',lo=alongX?'z1':'x1',hi=alongX?'z2':'x2';
      const cutLo=Math.min(road[lo],road.cycle?.[lo]??Infinity)-1.75;
      const cutHi=Math.max(road[hi],road.cycle?.[hi]??-Infinity)+1.75;
      parcels=parcels.flatMap(parcel=>{
        if (parcel[hi]<=cutLo||parcel[lo]>=cutHi) return [parcel];
        return [{...parcel,[hi]:Math.min(parcel[hi],cutLo)},
          {...parcel,[lo]:Math.max(parcel[lo],cutHi)}].filter(p=>p.x2-p.x1>=3.8&&p.z2-p.z1>=3.8);
      });
      for (const bay of road.bays??[]) {
        parcels=subtractBox(parcels,{x1:bay.x1-1.15,z1:bay.z1-1.15,x2:bay.x2+1.15,z2:bay.z2+1.15},3.8);
      }
    }
    for (const plaza of plazas) {
      parcels=subtractBox(parcels,{x1:plaza.x1-.4,z1:plaza.z1-.4,x2:plaza.x2+.4,z2:plaza.z2+.4},3.8);
    }
    for (const edge of alleyEdges) {
      const a=nodes[edge.from],b=nodes[edge.to];
      const cut=box(Math.min(a.x,b.x)-2.45,Math.min(a.z,b.z)-2.45,Math.max(a.x,b.x)+2.45,Math.max(a.z,b.z)+2.45);
      parcels=subtractBox(parcels,cut,3.8);
    }

    // Carve an authentic corner pocket plaza cutout on selected commercial/market/civic blocks.
    if (!openFacility&&!semiOpen&&(i+j*2+scene.variant)%4===0&&parcels.length) {
      const target=parcels[0];
      const w=target.x2-target.x1, d=target.z2-target.z1;
      if (w>10.5&&d>10.5) {
        const cw=clamp(w*.38,4.6,6.8), cd=clamp(d*.38,4.6,6.8);
        const cx1=(i+scene.variant)%2===0?target.x1:target.x2-cw;
        const cz1=(j+scene.variant)%2===0?target.z1:target.z2-cd;
        const pocket=box(cx1,cz1,cx1+cw,cz1+cd);
        plazas.push({...pocket,surface:family.surface==='brick'?'brick':'stone',corner:true});
        zones.push({...pocket,name:family.facility==='market'?'市集转角广场':'街角休憩广场',speed:1.02,kind:'plaza'});
        parcels=subtractBox(parcels,pocket,3.8);
      }
    }

    // In market squares, keep central blocks lower & more open for stalls.
    if (family.facility==='market'&&i===1&&j===1) continue;

    for (const parcel of parcels) {
      const width=parcel.x2-parcel.x1,depth=parcel.z2-parcel.z1;
      if (Math.min(width,depth)<3.8) continue;
      if (water.some(w=>boxesOverlap(parcel,w,1.0))) continue;
      if (edges.some(e=>segmentToBoxDist(nodes[e.from],nodes[e.to],parcel)<1.55)) continue;
      const maxFloors=family.id==='office'?7:family.id==='boulevard'?5:family.id==='oldtown'?4
        :family.facility==='works'||openFacility?2:4;
      const minFloors=Math.min(width,depth)<6?2:family.id==='office'?4:2;
      const floors=minFloors+Math.floor(random()*Math.max(1,maxFloors-minFloors+1));
      const height=3.5+(floors-1)*3.15;
      const storefront=!['works','park','clinic'].includes(family.facility)||(family.facility==='clinic'&&random()>.55);
      const facade=family.facility==='works'?'industrial':family.id==='office'?'glass'
        :family.id==='oldtown'?(random()<.55?'plaster':'brick'):random()<.5?'brick':'stone';
      buildings.push({
        ...parcel,kind:'building',height,floors,storefront,
        color:pick(wallPalette,random),facade,block:blockId,
      });
    }
  }

  // Strict geometric clearance check: guarantees no prop/tree ever blocks any
  // robot spawn, route segment, crossing, driving lane, or clips another object.
  const canPlace=(area,{
    edgeClear=1.55, nodeClear=1.78, roadClear=.32, buildClear=.25,
    propClear=.32, allowMedian=false, allowInBay=false,
  }={})=>{
    if (area.x1<bounds.x1+1||area.x2>bounds.x2-1||area.z1<bounds.z1+1||area.z2>bounds.z2-1) return false;
    if (!allowMedian) {
      for (const r of roads) {
        if (boxesOverlap(area,r,allowInBay?.08:roadClear)) return false;
        if (r.cycle&&boxesOverlap(area,r.cycle,roadClear)) return false;
      }
    }
    for (const c of crossings) if (boxesOverlap(area,c,1.55)) return false;
    for (const e of edges) if (segmentToBoxDist(nodes[e.from],nodes[e.to],area)<edgeClear) return false;
    for (const n of nodes) if (pointToBoxDist(n.x,n.z,area)<nodeClear) return false;
    for (const b of barriers) if (boxesOverlap(area,b,.35)) return false;
    for (const w of water) if (boxesOverlap(area,w,.45)) return false;
    for (const b of buildings) if (boxesOverlap(area,b,buildClear)) return false;
    for (const t of trees) if (boxesOverlap(area,t,propClear)) return false;
    for (const p of props) if (boxesOverlap(area,p,propClear)) return false;
    return true;
  };

  const addProp=(area,kind,height,color,extra={},opts={})=>{
    if (!canPlace(area,opts)) return false;
    props.push({...area,kind,height,color,...extra});
    return true;
  };

  const addTree=(x,z,scale,opts={})=>{
    const area=rect(x,z,.52,.52);
    if (!canPlace(area,{edgeClear:1.48,nodeClear:1.85,buildClear:.95,propClear:.65,...opts})) return false;
    trees.push({...area,x,z,kind:'tree',height:4.4*scale,scale});
    return true;
  };

  // 1. Curbside bus bays & delivery-van loading bays (creates authentic curbside occlusion!).
  for (const road of roads) {
    const alongX=road.axis==='h';
    for (const bay of road.bays??[]) {
      const cx=(bay.x1+bay.x2)/2, cz=(bay.z1+bay.z2)/2;
      if (bay.kind==='loading') {
        const w=alongX?4.55:2.02, d=alongX?2.02:4.55;
        const yaw=alongX?(bay.side>0?Math.PI/2:-Math.PI/2):(bay.side>0?0:Math.PI);
        const vanColor=pick(['#d6d9dc','#c58758','#6e869c','#d3c6ab'],random);
        if (addProp(rect(cx,cz,w,d),'parked_van',2.25,vanColor,{yaw},{allowInBay:true,edgeClear:1.45,buildClear:.35})) {
          // Place reflective traffic cones guarding rear/front corner of delivery bay.
          const offset=alongX?[w/2+.55,0]:[0,d/2+.55];
          addProp(rect(cx+offset[0],cz+offset[1],.36,.36),'cone',.72,'#e66b28',{},{allowInBay:true,edgeClear:1.28,propClear:.2});
          addProp(rect(cx-offset[0],cz-offset[1],.36,.36),'cone',.72,'#e66b28',{},{allowInBay:true,edgeClear:1.28,propClear:.2});
        }
      } else {
        const w=alongX?3.1:1.35, d=alongX?1.35:3.1;
        if (addProp(rect(cx,cz,w,d),'shelter',2.55,'#4c6670',{},{allowInBay:true,edgeClear:1.45,buildClear:.25})) {
          const sx=alongX?2.2:0, sz=alongX?0:2.2;
          addProp(rect(cx+sx,cz+sz,.58,.58),'bin',.92,'#4b5a58',{},{allowInBay:true,edgeClear:1.25,propClear:.2});
          addProp(rect(cx-sx,cz-sz,alongX?2.0:.72,alongX?.72:2.0),'bike_rack',1.05,'#4a565d',{},{allowInBay:true,edgeClear:1.28,propClear:.25});
        }
      }
    }
  }

  // 2. Road medians: low planted dividers & end-cap bollards strictly between crossings.
  for (const med of medians) {
    if (med.island) {
      zones.push({...med,name:'过街安全岛',speed:1.12,kind:'median'});
      continue;
    }
    const alongX=med.axis==='h';
    const lo=alongX?med.x1:med.z1, hi=alongX?med.x2:med.z2;
    const mid=alongX?(med.z1+med.z2)/2:(med.x1+med.x2)/2;
    if (hi-lo<3.2) continue;
    for (const endPos of [lo+.35,hi-.35]) {
      const bx=alongX?endPos:mid, bz=alongX?mid:endPos;
      addProp(rect(bx,bz,.24,.24),'bollard',.85,'#4a5258',{},{allowMedian:true,edgeClear:1.2,propClear:.18});
    }
    for (let p=lo+1.6;p<hi-1.2;p+=3.8) {
      const px=alongX?p:mid, pz=alongX?mid:p;
      const w=alongX?1.8:.64, d=alongX?.64:1.8;
      addProp(rect(px,pz,w,d),'planter',.72,'#8d8576',{},{allowMedian:true,edgeClear:1.2,propClear:.22});
    }
  }

  // 3. Crosswalk corner bollards (authentic urban pedestrian protection at major intersections).
  for (const [ci,c] of crossings.entries()) {
    const road=roads.find(r=>r.id===c.road);
    if (!road) continue;
    const alongX=road.axis==='h';
    const spots=alongX
      ? [[c.x1-1.35,c.z1-1.15],[c.x2+1.35,c.z2+1.15]]
      : [[c.x1-1.15,c.z1-1.35],[c.x2+1.15,c.z2+1.35]];
    if (ci%2===0) {
      for (const [bx,bz] of spots) {
        addProp(rect(bx,bz,.24,.24),'bollard',.85,'#3d4449',{},{edgeClear:1.22,nodeClear:1.45,roadClear:.22,propClear:.22});
      }
    }
  }

  // 4. Construction / work-zone cones, utility boxes & material containers near barriers.
  for (const [idx,b] of barriers.entries()) {
    const cx=(b.x1+b.x2)/2, cz=(b.z1+b.z2)/2;
    const horizontal=b.x2-b.x1>b.z2-b.z1;
    const offsets=horizontal?[[-1.4,-.9],[0,-1.05],[1.4,-.9]]:[[-.9,-1.4],[-1.05,0],[-.9,1.4]];
    for (const [ox,oz] of offsets) {
      addProp(rect(cx+ox,cz+oz,.36,.36),'cone',.72,'#e66b28',{},{edgeClear:1.22,nodeClear:1.4,propClear:.18});
    }
    if ((family.facility==='works'||idx===0)&&restricted.length) {
      const dx=horizontal?0:2.6, dz=horizontal?2.6:0;
      addProp(rect(cx+dx,cz+dz,3.6,2.2),'container',2.35,'#a45135',{},{edgeClear:1.45,buildClear:.4});
    }
  }

  // 5. Pocket plazas, market squares & outdoor cafe seating zones!
  let kioskCount=0, cafeCount=0, bikeRackCount=0, utilityCount=0;
  for (const [idx,plaza] of plazas.entries()) {
    const cx=(plaza.x1+plaza.x2)/2, cz=(plaza.z1+plaza.z2)/2;
    const pw=plaza.x2-plaza.x1, pd=plaza.z2-plaza.z1;
    // Place a central or corner kiosk / market stall cluster.
    if (family.facility==='market') {
      for (const [sx,sz] of [[-pw*.28,-pd*.26],[pw*.28,pd*.26],[-pw*.28,pd*.26]]) {
        addProp(rect(cx+sx,cz+sz,2.6,1.55),'stall',2.55,'#b5694e',{},{edgeClear:1.38,propClear:.45});
      }
    } else if (pw>6.5&&pd>6.5&&kioskCount<2) {
      const kx=cx+(idx%2===0?-pw*.26:pw*.26), kz=cz+(idx%3===0?-pd*.26:pd*.26);
      if (addProp(rect(kx,kz,2.35,1.65),'kiosk',2.65,'#4c5c64',{},{edgeClear:1.4,propClear:.45})) kioskCount++;
    }
    // Cafe seating tables & umbrellas in commercial/market/waterfront/boulevard/oldtown/office plazas.
    if (['commercial','market','water'].includes(family.facility)||family.id==='park'||family.id==='campus') {
      const cafeSpots=[
        [cx-pw*.26,cz-pd*.24],[cx+pw*.26,cz-pd*.24],
        [cx-pw*.26,cz+pd*.24],[cx+pw*.26,cz+pd*.24],
      ];
      let placedCafe=0;
      for (const [tx,tz] of cafeSpots) {
        if (cafeCount>=6) break;
        if (addProp(rect(tx,tz,1.35,1.35),'cafe_table',2.35,pick(['#b45a46','#497562','#4b6285','#c29248'],random),
          {},{edgeClear:1.35,propClear:.55})) { placedCafe++; cafeCount++; }
        if (placedCafe>=2) break;
      }
      if (placedCafe>0&&!plaza.corner) {
        zones.push({...plaza,name:'露天餐饮休闲区',speed:.95,kind:'cafe'});
      }
    }
    // Plaza perimeter benches, planters, bins, bollards & shade trees.
    for (const [dx,dz] of [[-pw*.36,0],[0,-pd*.36]]) {
      const bx=cx+dx, bz=cz+dz;
      if (Math.abs(dx)>Math.abs(dz)) {
        addProp(rect(bx,bz,.78,1.95),'bench',.84,'#826a52',{},{edgeClear:1.35,propClear:.4});
      } else {
        addProp(rect(bx,bz,1.95,.78),'bench',.84,'#826a52',{},{edgeClear:1.35,propClear:.4});
      }
    }
    for (const [sx,sz] of [[-1,-1],[1,1]]) {
      const px=cx+sx*(pw*.42), pz=cz+sz*(pd*.42);
      if (!addProp(rect(px,pz,.92,.92),'planter',.72,'#9c9382',{},{edgeClear:1.3,propClear:.35})) {
        addProp(rect(px,pz,.24,.24),'bollard',.85,'#42494d',{},{edgeClear:1.22,propClear:.22});
      }
    }
    addProp(rect(cx+pw*.32,cz+pd*.34,.58,.58),'bin',.92,'#4b5a58',{},{edgeClear:1.25,propClear:.25});
    addTree(cx-pw*.34,cz+pd*.34,.92+random()*.22);
  }

  // 6. Purposeful, balanced street-edge furniture rhythm along unblocked walkway edges (~65-95 props/scene).
  for (const [edgeIdx,edge] of edges.entries()) {
    if (edge.crossing) continue;
    const a=nodes[edge.from], b=nodes[edge.to];
    const span=Math.hypot(b.x-a.x,b.z-a.z);
    if (span<9.5) continue;
    const alongX=Math.abs(a.z-b.z)<1e-6;
    const steps=span>21?[.30,.68]:[.50];
    for (const [si,t] of steps.entries()) {
      const mx=a.x+(b.x-a.x)*t, mz=a.z+(b.z-a.z)*t;
      const side=((edgeIdx+si+scene.variant)%2===0)?1:-1;
      const offset=edge.alley?1.92:2.48;
      const fx=alongX?mx:mx+side*offset;
      const fz=alongX?mz+side*offset:mz;
      const roll=(edgeIdx*5+si*3+scene.variant)%10;
      if (roll===0||roll===5) {
        addTree(fx+(alongX?0:side*.28),fz+(alongX?side*.28:0),.86+random()*.28);
      } else if (roll===1) {
        const w=alongX?1.95:.74, d=alongX?.74:1.95;
        if (addProp(rect(fx,fz,w,d),'bench',.84,'#826a52',{},{edgeClear:1.55})&&edgeIdx%2===0) {
          const bx=alongX?fx+1.35:fx, bz=alongX?fz:fz+1.35;
          addProp(rect(bx,bz,.56,.56),'bin',.92,'#4b5a58',{},{edgeClear:1.50,propClear:.18});
        }
      } else if (roll===2) {
        const kind=family.facility==='transit'?'shelter':family.facility==='market'?'stall'
          :family.facility==='works'?'utility_box':'planter';
        const dims=kind==='shelter'?(alongX?[2.8,1.15]:[1.15,2.8])
          :kind==='stall'?(alongX?[2.4,1.35]:[1.35,2.4])
          :kind==='utility_box'?(alongX?[.95,.55]:[.55,.95])
          :(alongX?[1.45,.72]:[.72,1.45]);
        addProp(rect(fx,fz,dims[0],dims[1]),kind,kind==='shelter'||kind==='stall'?2.55:kind==='utility_box'?1.38:.72,
          kind==='stall'?'#a86048':'#7e776a',{},{edgeClear:1.55,buildClear:.18});
      } else if (roll===3&&bikeRackCount<4&&['boulevard','office','transit','school','campus','park','waterfront'].includes(family.id)) {
        const w=alongX?2.05:.72, d=alongX?.72:2.05;
        if (addProp(rect(fx,fz,w,d),'bike_rack',1.05,'#4c585f',{},{edgeClear:1.52,buildClear:.18})) bikeRackCount++;
      } else if (roll===4&&cafeCount<6&&['commercial','market','water'].includes(family.facility)) {
        if (addProp(rect(fx+(alongX?0:side*.32),fz+(alongX?side*.32:0),1.32,1.32),'cafe_table',2.35,
          pick(['#b45a46','#497562','#4b6285','#c29248'],random),{},{edgeClear:1.56,buildClear:.22})) cafeCount++;
      } else if (roll===6&&utilityCount<5) {
        const w=alongX?.95:.55, d=alongX?.55:.95;
        if (addProp(rect(fx+(alongX?0:side*.24),fz+(alongX?side*.24:0),w,d),'utility_box',1.38,'#788184',
          {},{edgeClear:1.52,buildClear:.14})) utilityCount++;
      } else if (roll===7) {
        addProp(rect(fx,fz,.58,.58),'bin',.92,'#4b5a58',{},{edgeClear:1.50,buildClear:.16});
      } else if (roll===8) {
        const step=alongX?[1.2,0]:[0,1.2];
        addProp(rect(fx-step[0]/2,fz-step[1]/2,.24,.24),'bollard',.85,'#42494d',{},{edgeClear:1.48,propClear:.22});
        addProp(rect(fx+step[0]/2,fz+step[1]/2,.24,.24),'bollard',.85,'#42494d',{},{edgeClear:1.48,propClear:.22});
      } else if (roll===9&&kioskCount<3&&['commercial','transit','market','school'].includes(family.facility)) {
        const w=alongX?2.25:1.55, d=alongX?1.55:2.25;
        if (addProp(rect(fx+(alongX?0:side*.42),fz+(alongX?side*.42:0),w,d),'kiosk',2.65,'#4d5e66',
          {},{edgeClear:1.58,buildClear:.25})) kioskCount++;
      }
    }
  }

  // 7. Park / Waterfront / Campus / Open-block tree groves & scenic overlook benches.
  for (let j=0;j<zs.length-1;j++) for (let i=0;i<xs.length-1;i++) {
    const mx=(xs[i]+xs[i+1])/2, mz=(zs[j]+zs[j+1])/2;
    const w=xs[i+1]-xs[i], d=zs[j+1]-zs[j];
    const groveDensity=openFacility?6:family.id==='campus'||family.id==='school'?4:2;
    for (let k=0;k<groveDensity;k++) {
      const tx=mx+(random()-.5)*(w-9), tz=mz+(random()-.5)*(d-9);
      addTree(tx,tz,.82+random()*.42);
    }
  }

  // 8. Authentic partial sidewalk encroachments (construction cones, cafe umbrellas, stalls,
  // bike racks, planters) that narrow one side of the walkway while guaranteeing >= 1.65 m
  // passable clearance on the opposite side — forces visual/spatial weaving instead of blind line-following!
  const encroachmentRate=['nightmarket','market','works','oldtown','plaza','boulevard'].includes(family.id)?0.68:0.46;
  const pointFree=(px,pz,margin=0.72)=>{
    if (px<bounds.x1+1.2||px>bounds.x2-1.2||pz<bounds.z1+1.2||pz>bounds.z2-1.2) return false;
    const probe=rect(px,pz,margin*2,margin*2);
    for (const r of roads) {
      if (boxesOverlap(probe,r,.15)||(r.cycle&&boxesOverlap(probe,r.cycle,.15))) return false;
    }
    if (buildings.some(b=>boxesOverlap(probe,b,.12))) return false;
    if (water.some(w=>boxesOverlap(probe,w,.25))) return false;
    if (barriers.some(b=>boxesOverlap(probe,b,.2))) return false;
    if (trees.some(t=>boxesOverlap(probe,t,.15))) return false;
    if (props.some(p=>boxesOverlap(probe,p,.15))) return false;
    return true;
  };
  let encroachCount=0;
  for (const [edgeIdx,edge] of edges.entries()) {
    if (edge.crossing||edge.alley) continue;
    const a=nodes[edge.from], b=nodes[edge.to];
    const span=Math.hypot(b.x-a.x,b.z-a.z);
    if (span<15.5) continue;
    if (random()>encroachmentRate) continue;
    const alongX=Math.abs(a.z-b.z)<1e-6;
    const slots=span>24?[0.34,0.66]:[0.50];
    for (const [si,t] of slots.entries()) {
      if (encroachCount>=14) break;
      const mx=a.x+(b.x-a.x)*t, mz=a.z+(b.z-a.z)*t;
      const side=((edgeIdx+si+scene.variant)%2===0)?1:-1;
      // Verify the opposite lane (at -side * 1.15m) has wide unobstructed clearance (>= 1.65m corridor)
      const oppX=alongX?mx:mx-side*1.12;
      const oppZ=alongX?mz-side*1.12:mz;
      if (!pointFree(oppX,oppZ,0.78)) continue;
      // Place compact real-world sidewalk encroachment on +side encroaching to ~0.42m from centerline
      const roll=(edgeIdx*7+si*3+scene.variant)%6;
      const lat=0.86;
      const ex=alongX?mx:mx+side*lat;
      const ez=alongX?mz+side*lat:mz;
      const opts={edgeClear:0.32,nodeClear:5.0,roadClear:0.42,buildClear:0.28,propClear:0.42};
      let ok=false;
      if (roll===0||family.facility==='works') {
        // Twin reflective construction cones partially jutting into walkway
        const c1=rect(ex+(alongX?-.42:0),ez+(alongX?0:-.42),.34,.34);
        const c2=rect(ex+(alongX?.42:0),ez+(alongX?0:.42),.34,.34);
        ok=addProp(c1,'cone',.72,'#e66b28',{},opts);
        if (ok) addProp(c2,'cone',.72,'#e66b28',{},{...opts,propClear:.16});
      } else if (roll===1&&(family.facility==='market'||family.id==='nightmarket'||family.id==='boulevard')) {
        // Sidewalk cafe table / small vendor display encroaching on one side
        ok=addProp(rect(ex+(alongX?0:side*.18),ez+(alongX?side*.18:0),.92,.92),'cafe_table',2.25,
          pick(['#b45a46','#497562','#c29248'],random),{},opts);
      } else if (roll===2) {
        // Curbside waste bin + bollard pinch
        ok=addProp(rect(ex,ez,.56,.56),'bin',.92,'#4b5a58',{},opts);
      } else if (roll===3) {
        // Sidewalk flower planter box
        const w=alongX?1.15:.58, d=alongX?.58:1.15;
        ok=addProp(rect(ex,ez,w,d),'planter',.72,'#8d8576',{},opts);
      } else if (roll===4) {
        // Shared bike parking rack jutting onto sidewalk edge
        const w=alongX?1.45:.56, d=alongX?.56:1.45;
        ok=addProp(rect(ex+(alongX?0:side*.12),ez+(alongX?side*.12:0),w,d),'bike_rack',1.02,'#4c585f',{},opts);
      } else {
        // Street utility box narrowing sidewalk
        const w=alongX?.82:.50, d=alongX?.50:.82;
        ok=addProp(rect(ex,ez,w,d),'utility_box',1.35,'#788184',{},opts);
      }
      if (ok) encroachCount++;
    }
  }

  return {...detail,buildings,trees,props,water,zones,plazas,medians,designVersion:urbanDesignVersion};
}
