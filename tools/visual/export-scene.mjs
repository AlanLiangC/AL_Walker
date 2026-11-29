import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { CityEngine } from '../../src/engine.mjs';
import { buildings, furniture, lightPoles, streetLamps, surfaceAt, tasks, trees } from '../../src/city.mjs';
import { domainProfiles } from '../../src/domain.mjs';
import { actorMesh, cityMesh, Mesh, pedestrianLeg } from '../../src/geometry.mjs';
import { referenceStyles } from '../../src/reference-styles.mjs';
import { sceneCatalog, episodeCatalog, challengeCatalog } from '../../src/scene-families.mjs';
import { getUrbanScene } from '../../src/urban-scene.mjs';
import { trafficPalette } from '../../src/urban-traffic.mjs';
import { urbanMesh } from '../../src/urban-geometry.mjs';
import { randomSource } from '../../src/math.mjs';

const [episodeId,directory,...options]=process.argv.slice(2);
function saveMesh(file,mesh) {
  writeFileSync(join(directory,file),Buffer.from(Float32Array.from(mesh.data).buffer));
  return file;
}

const actorKinds=['car','van','bike','pedestrian'];
const classicTasks=tasks.map(task=>task.id);
const actorKeys=[...new Set([...actorKinds.flatMap(kind=>trafficPalette.map(color=>kind+':'+color)),
  ...new CityEngine().actors.map(actor=>actor.kind+':'+actor.color)])];
function exportLayout(layout, pbr, externalFrontage) {
  const streetKit=options.includes('--street-kit');
  const posts=layout.posts.filter(post=>!['stop','yield'].includes(layout.crossings.find(c=>c.id===post.crossing).mode))
    .map(post=>layout.authored?{...post,redY:layout.surfaceAt(post.x,post.z)+2.45,
      greenY:layout.surfaceAt(post.x,post.z)+2.18}:post);
  const signMesh=new Mesh();
  return {
    world:saveMesh('world.f32',urbanMesh(layout,{groundedMarkings:true,signMesh,pbr,externalFrontage,streetKit})),
    signs:saveMesh('signs.f32',signMesh),posts,
    lamps:layout.authored?layout.lamps.map(([x,z])=>[x,z,layout.surfaceAt(x,z)+4.59,0]):layout.lamps,
    storefronts:externalFrontage&&!streetKit?layout.buildings.filter(building=>building.storefront):[],
    ...(layout.authored?{nativeDistrict:'bistro/exterior.usdc'}:streetKit?{streetAssets:streetAssets(layout,true)}:{}),
    ...(!layout.authored&&streetKit?{districtDesign:'urban-district-v2',
      districtBuildings:layout.buildings.map(building=>({...building,
        storefront:!!building.storefront&&['commercial','transit','market'].includes(layout.family.facility)})),
      districtBounds:layout.bounds}:{}),
  };
}
const instances=engine=>engine.actors.map(({id,kind,color})=>({id,mesh:kind+':'+color}));

function streetAssets({buildings,trees,props,lamps,surfaceAt,family,bounds,seed},redesigned=false) {
  const lowRise=['oldtown','market','works','depot','park','waterfront'].includes(family.id);
  const buildingAssets=redesigned?[]:buildings.map((item,index)=>{
    const type=lowRise||item.height<8 ? 'rowhouses' :
      item.height>13||index%3===1 ? 'corner-apartments' : 'apartments';
    return {asset:type,...item,y:surfaceAt((item.x1+item.x2)/2,(item.z1+item.z2)/2)};
  });
  const treeAssets=trees.map(({x,z,scale},index)=>{
    const width=scale*(3.8+(index%5)*.17), depth=width*.87;
    return {asset:'tree',x1:x-width/2,x2:x+width/2,z1:z-depth/2,z2:z+depth/2,
      y:surfaceAt(x,z),height:scale*(5.2+(index%4)*.38)};
  });
  const propAssets=props.filter(item=>['bench','planter','bin'].includes(item.kind)).map((item,index)=>{
    const [x,z]=[(item.x1+item.x2)/2,(item.z1+item.z2)/2];
    const asset=item.kind==='planter'&&index%3===2?'bin':item.kind;
    const width=Math.min(item.x2-item.x1,asset==='bench'?2.3:.63);
    const depth=Math.min(item.z2-item.z1,asset==='bench'?.90:.63);
    return {asset,x1:x-width/2,x2:x+width/2,z1:z-depth/2,z2:z+depth/2,
      y:surfaceAt(x,z),height:asset==='planter'?Math.min(item.height,1.32):item.height};
  });
  const lampAssets=lamps.map(([x,z])=>({asset:'lamp',x1:x-.23,x2:x+.23,z1:z-.41,z2:z+.13,
    y:surfaceAt(x,z),height:4.68}));
  const skyline=[];
  const random=randomSource(seed^0xa127fd);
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
  return [...buildingAssets,...treeAssets,...propAssets,...lampAssets,...skyline];
}

if (episodeId==='--catalog') {
  console.log(JSON.stringify({
    scenes:[...sceneCatalog.map(scene=>scene.id),'classic-city'],
    episodes:Object.fromEntries([...episodeCatalog.map(episode=>[episode.id,episode.sceneId]),
      ...challengeCatalog.map(episode=>[episode.id,episode.sceneId]),...classicTasks.map(id=>[id,'classic-city'])]),
    domains:Object.keys(domainProfiles),looks:referenceStyles.map(([id])=>id),actorKeys,
  }));
} else if (episodeId==='--roster') {
  const [seed,domain]=options;
  const selection=classicTasks.includes(directory)?{taskId:directory}:{episodeId:directory};
  const engine=new CityEngine({...selection,seed:Number(seed),domain});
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
    if (episodeId==='classic-city') {
      const streetKit=options.includes('--street-kit');
      const posts=lightPoles.map(post=>({...post,face:.213,
        redY:surfaceAt(post.x,post.z)+2.83,greenY:surfaceAt(post.x,post.z)+2.44}));
      const lamps=streetLamps.map(([x,z])=>[x,z,surfaceAt(x,z)+4.57,z>0?-.88:.88]);
      const visual=streetKit?streetAssets({buildings,trees:trees.map(([x,z],i)=>({x,z,scale:.88+(i%7)*.084})),
        props:furniture,lamps:[],surfaceAt,family:{id:'classic-city'}}):[];
      console.log(JSON.stringify({world:saveMesh('world.f32',cityMesh({streetKit})),signs:saveMesh('signs.f32',new Mesh()),
        posts,lamps,storefronts:[],streetAssets:visual}));
    } else {
      console.log(JSON.stringify(exportLayout(getUrbanScene(episodeId),true,options.includes('--frontage'))));
    }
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
