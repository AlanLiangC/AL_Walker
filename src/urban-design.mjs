import { box } from './city.mjs';
import { randomSource } from './math.mjs';

export const urbanDesignVersion='urban-district-v2';

// Traffic lanes, crossings and the navigation graph remain authoritative. The
// new parcels live between them and are also used by the collision world.
export function designUrbanBlocks(family,scene,xs,zs,roads,detail) {
  if (!['commercial','transit','clinic','market','works'].includes(family.facility)) return detail;
  const random=randomSource(scene.seed^0x6ad321);
  const buildings=[];
  const clearance=3.2;
  for (let j=0;j<zs.length-1;j++) for (let i=0;i<xs.length-1;i++) {
    let parcels=[box(xs[i]+clearance,zs[j]+clearance,xs[i+1]-clearance,zs[j+1]-clearance)];
    for (const road of roads) {
      const alongX=road.axis==='h',lo=alongX?'z1':'x1',hi=alongX?'z2':'x2';
      const cutLo=Math.min(road[lo],road.cycle?.[lo]??Infinity)-1.6;
      const cutHi=Math.max(road[hi],road.cycle?.[hi]??-Infinity)+1.6;
      parcels=parcels.flatMap(parcel=>{
        if (parcel[hi]<=cutLo||parcel[lo]>=cutHi) return [parcel];
        return [{...parcel,[hi]:Math.min(parcel[hi],cutLo)},
          {...parcel,[lo]:Math.max(parcel[lo],cutHi)}].filter(p=>p.x2-p.x1>3.6&&p.z2-p.z1>3.6);
      });
    }
    for (const parcel of parcels) {
      const width=parcel.x2-parcel.x1,depth=parcel.z2-parcel.z1;
      if (Math.min(width,depth)<3.6) continue;
      const floors=Math.min(width,depth)<6?2:family.facility==='works'?2:3+Math.floor(random()*3);
      buildings.push({...parcel,kind:'building',height:3.5+(floors-1)*3.15,
        floors,storefront:family.facility!=='works',color:['#b5b0a2','#b1a093','#a8ada9'][Math.floor(random()*3)],
        facade:family.facility==='works'?'industrial':random()<.52?'brick':'stone',block:j*4+i});
    }
  }
  const overlap=(x,z,r)=>buildings.some(b=>x+r>b.x1&&x-r<b.x2&&z+r>b.z1&&z-r<b.z2)
    || roads.some(b=>x+r>b.x1&&x-r<b.x2&&z+r>b.z1&&z-r<b.z2);
  const trees=[],props=[];
  for (let j=0;j<zs.length;j++) for (let i=0;i<xs.length;i++) {
    const x=xs[i]+2.48,z=zs[j]+2.48;
    if ((i+j+scene.variant)%3!==0&&!overlap(x,z,.4)) {
      trees.push({...box(x-.23,z-.23,x+.23,z+.23),x,z,kind:'tree',height:4.8,
        scale:.90+random()*.22});
    }
    const px=xs[i]-2.25,pz=zs[j]+2.55;
    if ((i+j)%3===0&&!overlap(px,pz,1.0)) {
      const kind=family.facility==='transit'?'shelter':family.facility==='market'?'stall':'bench';
      props.push({...box(px-1.04,pz-.35,px+1.04,pz+.35),kind,
        height:kind==='bench'?.82:2.5,color:'#82715d'});
    }
  }
  return {...detail,buildings,trees,props,designVersion:urbanDesignVersion};
}
