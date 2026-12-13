import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { CityEngine } from '../../src/engine.mjs';
import { domainProfiles } from '../../src/domain.mjs';
import { actorMesh, Mesh, pedestrianLeg } from '../../src/geometry.mjs';
import { referenceStyles } from '../../src/reference-styles.mjs';
import { sceneCatalog, episodeCatalog, challengeCatalog, socialCatalog } from '../../src/scene-families.mjs';
import { encounterColors } from '../../src/social-encounters.mjs';
import { getUrbanScene } from '../../src/urban-scene.mjs';
import { trafficPalette } from '../../src/urban-traffic.mjs';
import { urbanMesh } from '../../src/urban-geometry.mjs';
import { randomSource } from '../../src/math.mjs';
import { material } from '../../src/materials.mjs';

const [episodeId,directory,...options]=process.argv.slice(2);
function saveMesh(file,mesh) {
  writeFileSync(join(directory,file),Buffer.from(Float32Array.from(mesh.data).buffer));
  return file;
}

const actorKinds=['car','van','bike','pedestrian'];
const actorKeys=[...new Set([
  ...actorKinds.flatMap(kind=>trafficPalette.map(color=>kind+':'+color)),
  ...Object.entries(encounterColors).map(([kind,color])=>kind+':'+color),
])];
function exportLayout(layout, pbr, externalFrontage) {
  const streetKit=options.includes('--street-kit');
  const posts=layout.posts.filter(post=>!['stop','yield'].includes(layout.crossings.find(c=>c.id===post.crossing).mode))
    .map(post=>layout.authored?{...post,redY:layout.surfaceAt(post.x,post.z)+2.45,
      greenY:layout.surfaceAt(post.x,post.z)+2.18}:post);
  const signMesh=new Mesh();
  const kit=streetKit&&!layout.authored?streetAssets(layout,true):null;
  const {seed,bounds,roads,nodes,trees,water,props,lamps,edges,buildings,plazas,zones,cycleLanes,barriers}=layout;
  const world=urbanMesh(layout,{groundedMarkings:true,signMesh,pbr,externalFrontage,streetKit});
  if (kit&&layout.family.id==='waterfront') {
    // Continue the harbour from the south edge of the chart. Keep the
    // walkable promenade, coping and inland basins at their physical extents.
    world.flat(bounds.x1-185,bounds.z2,bounds.x2+185,bounds.z2+185,-.024,'#224a59',material.water);
  }
  return {
    world:saveMesh('world.f32',world),
    signs:saveMesh('signs.f32',signMesh),posts,
    lamps:layout.authored?layout.lamps.map(([x,z])=>[x,z,layout.surfaceAt(x,z)+4.59,0]):layout.lamps,
    storefronts:externalFrontage&&!streetKit?layout.buildings.filter(building=>building.storefront):[],
    ...(layout.authored?{nativeDistrict:'bistro/exterior.usdc'}:kit?{streetAssets:kit.assets,parkedVehicles:kit.parkedVehicles}:{}),
    ...(!layout.authored&&streetKit?{districtDesign:layout.designVersion,districtFamily:layout.family.id,
      streetscape:{seed,bounds,roads,nodes,water,props,lamps,edges,buildings,plazas,zones,cycleLanes,barriers,
        trees:trees.map((t,i)=>({...t,palm:layout.family.id==='waterfront'&&i%3===0})),
        grass:['park','water','school'].includes(layout.family.facility)&&layout.family.density<=5},
      districtBuildings:layout.buildings.map(building=>({...building,
        storefront:!!building.storefront&&['commercial','transit','market','water','clinic'].includes(layout.family.facility)})),
      districtBounds:layout.bounds}:{}),
  };
}
const instances=engine=>engine.actors.map(({id,kind,color})=>({id,mesh:kind+':'+color}));

function streetAssets({buildings,trees,props,barriers,lamps,posts,roads,surfaceAt,family,bounds,seed},redesigned=false) {
  const lowRise=['oldtown','market','works','depot','park','waterfront'].includes(family.id);
  const buildingAssets=redesigned?[]:buildings.map((item,index)=>{
    const type=lowRise||item.height<8 ? 'rowhouses' :
      item.height>13||index%3===1 ? 'corner-apartments' : 'apartments';
    return {asset:type,...item,y:surfaceAt((item.x1+item.x2)/2,(item.z1+item.z2)/2)};
  });
  const treeAssets=trees.map(({x,z,scale},index)=>{
    const alt=index%2===1;
    const width=scale*(alt ? 3.9+(index%4)*.18 : 3.8+(index%5)*.17), depth=width*(alt ? .94 : .87);
    const height=scale*(alt ? 4.5+(index%3)*.35 : 5.2+(index%4)*.38);
    return {asset:alt?'treeStreet2':'treeStreet',x1:x-width/2,x2:x+width/2,z1:z-depth/2,z2:z+depth/2,
      y:surfaceAt(x,z)-.03,height};
  });
  // The waterfront replaces one in three trees at the same root.
  const fernAssets=trees.flatMap(({x,z,scale},index)=>{
    if (!['park','campus','waterfront','school'].includes(family.id) && index%2!==0) return [];
    const r=.52*scale;
    const ox=(index%2===0?.24:-.24)*scale, oz=((index%3)-1)*.20*scale;
    return [{asset:'fern',x1:x+ox-r,x2:x+ox+r,z1:z+oz-r,z2:z+oz+r,
      y:surfaceAt(x,z)-.03,height:.42*scale}];
  });
  const parkedVehicles=[];
  const oriented=(asset,item,wDef,dDef,hDef)=>{
    const x=(item.x1+item.x2)/2, z=(item.z1+item.z2)/2;
    const dx=item.x2-item.x1, dz=item.z2-item.z1;
    const alongZ=dz>dx;
    const w=wDef ?? Math.max(dx,dz);
    const d=dDef ?? Math.min(dx,dz);
    const yaw=item.yaw!==undefined ? -item.yaw*180/Math.PI : (alongZ ? 90 : 0);
    return {asset,x1:item.x1,x2:item.x2,z1:item.z1,z2:item.z2,y:surfaceAt(x,z),height:hDef??item.height,w,d,yaw};
  };
  const propAssets=[];
  let hasUtil=false;
  for (const [index,item] of [...props,...(barriers??[])].entries()) {
    const x=(item.x1+item.x2)/2, z=(item.z1+item.z2)/2;
    const dx=item.x2-item.x1, dz=item.z2-item.z1;
    const y=surfaceAt(x,z);
    if (item.kind==='bench') {
      propAssets.push(oriented('bench',item,Math.min(Math.max(dx,dz),2.3),Math.min(Math.min(dx,dz),.88),Math.max(item.height,.82)));
    } else if (item.kind==='planter') {
      const asset=index%5===4?'bin':'planter';
      const sz=asset==='planter'?Math.min(Math.max(dx,dz),1.05):.62;
      propAssets.push({asset,x1:x-sz/2,x2:x+sz/2,z1:z-sz/2,z2:z+sz/2,y,height:asset==='planter'?Math.min(item.height,1.28):.90});
    } else if (item.kind==='bin') {
      propAssets.push({asset:'bin',x1:x-.31,x2:x+.31,z1:z-.31,z2:z+.31,y,height:item.height??.90});
    } else if (item.kind==='shelter') {
      propAssets.push(oriented('bus_shelter',item,Math.max(dx,dz,3.0),Math.max(Math.min(dx,dz),1.35),Math.max(item.height,2.52)));
    } else if (item.kind==='stall') {
      propAssets.push(oriented('market_stall',item,Math.max(dx,dz,2.45),Math.max(Math.min(dx,dz),1.62),Math.max(item.height,2.48)));
    } else if (item.kind==='cafe_table') {
      const r=Math.max(dx,dz,1.45)/2;
      propAssets.push({asset:'cafe_table',x1:x-r,x2:x+r,z1:z-r,z2:z+r,y,height:Math.max(item.height,2.35)});
    } else if (item.kind==='kiosk') {
      propAssets.push(oriented('kiosk',item,Math.max(dx,dz,2.35),Math.max(Math.min(dx,dz),1.65),Math.max(item.height,2.62)));
    } else if (item.kind==='bike_rack') {
      propAssets.push(oriented('bike_rack',item,Math.max(dx,dz,2.05),Math.max(Math.min(dx,dz),.85),Math.max(item.height,.98)));
    } else if (item.kind==='bollard') {
      propAssets.push({asset:'bollard',x1:x-.12,x2:x+.12,z1:z-.12,z2:z+.12,y,height:item.height??.85});
    } else if (item.kind==='cone') {
      propAssets.push({asset:'traffic_cone',x1:x-.18,x2:x+.18,z1:z-.18,z2:z+.18,y,height:item.height??.72});
    } else if (item.kind==='utility_box') {
      hasUtil=true;
      propAssets.push(oriented('utility_box',item,Math.max(dx,dz,.92),Math.max(Math.min(dx,dz),.54),item.height??1.38));
    } else if (item.kind==='container') {
      propAssets.push(oriented('container',item,Math.max(dx,dz,3.8),Math.max(Math.min(dx,dz),2.3),Math.max(item.height,2.42)));
    } else if (item.kind==='barrier') {
      const len=Math.max(dx,dz);
      const count=Math.max(1,Math.round(len/2.15));
      const alongZ=dz>dx;
      for (let k=0;k<count;k++) {
        const frac=(k+.5)/count-.5;
        const bx=alongZ?x:x+frac*len, bz=alongZ?z+frac*len:z;
        const segW=len/count-.08;
        propAssets.push({asset:'barricade',x1:bx-segW/2,x2:bx+segW/2,z1:bz-.26,z2:bz+.26,
          y,height:Math.max(item.height,1.16),w:segW,d:.52,yaw:alongZ?90:0});
      }
      // Flanking high-visibility orange safety cones at both ends of construction barricade
      for (const s of [-1,1]) {
        const cx=alongZ?x:x+s*(len/2+.36), cz=alongZ?z+s*(len/2+.36):z;
        propAssets.push({asset:'traffic_cone',x1:cx-.18,x2:cx+.18,z1:cz-.18,z2:cz+.18,y:surfaceAt(cx,cz),height:.72});
      }
    } else if (item.kind==='parked_van') {
      const yaw=item.yaw!==undefined ? item.yaw : (dx>dz ? Math.PI/2 : 0);
      const color=trafficPalette[index%trafficPalette.length];
      parkedVehicles.push({kind:'van',x,z,y,yaw,color});
    }
  }
  const lampAssets=lamps.map(([x,z])=>({asset:'lamp',x1:x-.22,x2:x+.22,z1:z-.78,z2:z+.16,
    y:surfaceAt(x,z),height:4.73}));
  const hydrantAssets=lamps.filter((_,i)=>i%4===1).map(([x,z])=>({
    asset:'hydrant',x1:x+.24,x2:x+.50,z1:z-.14,z2:z+.14,y:surfaceAt(x,z),height:.78}));

  // Architectural wall-mounted AC units (high above head height, zero ground collision) & flush storefront A-frame boards
  const facadeDressing=[];
  for (const [bIdx,b] of buildings.entries()) {
    const bw=b.x2-b.x1, bd=b.z2-b.z1;
    if (b.height>=6.0 && bw>4.2 && bd>4.2 && bIdx%2===0) {
      const side=bIdx%4;
      const mountY=b.height>9.5 ? 6.85 : 3.95;
      if (side===0) {
        const ax=b.x1+bw*.30;
        facadeDressing.push({asset:'ac_unit',x1:ax-.40,x2:ax+.40,z1:b.z2,z2:b.z2+.38,y:mountY,height:.78,w:.80,d:.38,yaw:0});
      } else if (side===2) {
        const ax=b.x1+bw*.68;
        facadeDressing.push({asset:'ac_unit',x1:ax-.40,x2:ax+.40,z1:b.z1-.38,z2:b.z1,y:mountY,height:.78,w:.80,d:.38,yaw:180});
      }
    }
    if (b.storefront && ['commercial','market','transit','water'].includes(family.facility) && bw>5.0 && bIdx%2===1) {
      // Flush sidewalk chalkboard A-frame tucked tightly against shop wall (0.28m projection)
      const sx=b.x1+bw*.24, sz=b.z2+.26;
      facadeDressing.push({asset:'shop_board',x1:sx-.26,x2:sx+.26,z1:sz-.20,z2:sz+.20,y:surfaceAt(sx,sz),height:.88,w:.52,d:.40,yaw:12});
    }
  }
  // Subtle non-intrusive utility boxes tucked beside select lamp poles if none explicitly emitted
  if (!hasUtil && lamps.length) {
    for (const [i,[lx,lz]] of lamps.entries()) {
      if (i%6!==2) continue;
      facadeDressing.push({asset:'utility_box',x1:lx-.96,x2:lx-.08,z1:lz-.26,z2:lz+.26,
        y:surfaceAt(lx-.52,lz),height:1.34,w:.88,d:.52,yaw:0});
    }
  }
  // Subtle architectural corner bollards paired tightly with select lamp posts
  for (const [i,[lx,lz]] of lamps.entries()) {
    if (i%3!==0) continue;
    facadeDressing.push({asset:'bollard',x1:lx+.28,x2:lx+.50,z1:lz-.11,z2:lz+.11,
      y:surfaceAt(lx+.39,lz),height:.84});
  }

  const skyline=[];
  const random=randomSource(seed^0xa127fd);
  if (bounds&&redesigned&&['park','campus','waterfront','school','clinic'].includes(family.id)) {
    // The low-detail groves stand beyond the episode limits, clear of the
    // navigable paths. Group trees instead of evenly spacing a perimeter row.
    for (const side of [-1,1]) for (const horizontal of [true,false]) {
      if (family.id==='waterfront'&&horizontal&&side===1) continue;
      const [first,last]=horizontal?[bounds.x1,bounds.x2]:[bounds.z1,bounds.z2];
      const limit=horizontal?(side<0?bounds.z1:bounds.z2):(side<0?bounds.x1:bounds.x2);
      for (let i=0;i<3;i++) {
        const center=first+(i+.18+random()*.64)*(last-first)/3;
        for (let j=-1;j<=1;j++) {
          const along=center+j*(3.5+random()*2.5),edge=limit+side*(6+random()*6);
          const [x,z]=horizontal?[along,edge]:[edge,along];
          const r=2.1+random()*2.4;
          skyline.push({asset:'grove',x1:x-r,x2:x+r,z1:z-r,z2:z+r,y:-.35,height:r*(1.77+random()*.89)});
        }
      }
    }
  }
  if (bounds&&!redesigned) {
    for (const side of [-1,1]) for (const horizontal of [true,false]) {
      const [first,last]=horizontal?[bounds.x1,bounds.x2]:[bounds.z1,bounds.z2];
      const limit=horizontal?(side<0?bounds.z1:bounds.z2):(side<0?bounds.x1:bounds.x2);
      for (let along=first-11;along<last+11;along+=14+random()*8) {
        const edge=limit+side*(8+random()*6);
        const [x,z]=horizontal?[along,edge]:[edge,along];
        const width=7+random()*7,depth=7+random()*5;
        const asset=lowRise?'rowhouses':random()>.44?'apartments':'corner-apartments';
        skyline.push({asset,x1:x-width/2,x2:x+width/2,z1:z-depth/2,z2:z+depth/2,
          y:0,height:(lowRise?6:10)+random()*(lowRise?5:10)});
      }
    }
  }
  return {
    assets:[...buildingAssets,...treeAssets.filter((_,i)=>family.id!=='waterfront'||i%3!==0),...fernAssets,...propAssets,...lampAssets,...hydrantAssets,...facadeDressing,...skyline],
    parkedVehicles,
  };
}

if (episodeId==='--catalog') {
  console.log(JSON.stringify({
    scenes:sceneCatalog.map(scene=>scene.id),
    nativeMaps:Object.fromEntries(sceneCatalog.filter(scene=>scene.family==='native')
      .map(scene=>[scene.id,scene.nativeMap??'Town10HD_Opt'])),
    episodes:Object.fromEntries([...episodeCatalog,...challengeCatalog,...socialCatalog]
      .map(episode=>[episode.id,episode.sceneId])),
    domains:Object.keys(domainProfiles),looks:referenceStyles.map(([id])=>id),actorKeys,
  }));
} else if (episodeId==='--roster') {
  const [seed,domain]=options;
  const engine=new CityEngine({episodeId:directory,seed:Number(seed),domain});
  console.log(JSON.stringify({instances:instances(engine),environment:engine.domain}));
} else {
  if (!episodeId||!directory) throw Error('Usage: node tools/visual/export-scene.mjs EPISODE DIRECTORY');
  mkdirSync(directory,{recursive:true});
  if (episodeId==='--models') {
    const actors=Object.fromEntries(actorKeys.filter(key=>!key.startsWith('pedestrian:')).map((key,i)=>{
      const [kind,color]=key.split(':');
      return [key,kind==='bike'?saveMesh('bike-'+i+'.f32',actorMesh({kind,color})):null];
    }));
    console.log(JSON.stringify({actors}));
  } else if (options.includes('--layout')) {
    console.log(JSON.stringify(exportLayout(getUrbanScene(episodeId),true,options.includes('--frontage'))));
  } else {
    const engine=new CityEngine({episodeId});
    const actors={};
    for (const actor of engine.actors) {
      const key=actor.kind+':'+actor.color;
      if (!actors[key]) actors[key]=saveMesh('actor-'+Object.keys(actors).length+'.f32',actorMesh(actor,{detail:true}));
    }
    const bundle={
      scene:engine.world.episode.sceneId,episode:engine.world.episode.id,seed:engine.seed,
      ...exportLayout(engine.world.layout,options.includes('--pbr'),options.includes('--frontage')),
      actors,instances:instances(engine),
      legs:[-1,-.5,0,.5,1].map((swing,index)=>saveMesh('legs-'+index+'.f32',pedestrianLeg(swing))),
    };
    writeFileSync(join(directory,'scene.json'),JSON.stringify(bundle,null,2)+'\n');
    console.log(bundle.scene,Object.keys(actors).length,'actor meshes',bundle.posts.length,'signal poles');
  }
}
