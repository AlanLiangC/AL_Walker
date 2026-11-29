import { distance, heading, randomSource } from './math.mjs';

function path(points) {
  let length=0;
  const segments=points.slice(1).map((to,i)=>{
    const from=points[i],span=distance(from,to),segment={from,to,at:length,span,yaw:heading(from,to)};
    length+=span;return segment;
  }).filter(s=>s.span>.01);
  return {segments,length};
}

const streetRoutes=new WeakMap();

function roadRoutes(layout) {
  if(streetRoutes.has(layout))return streetRoutes.get(layout);
  const routes=layout.native.drivingRoutes.map(points=>{
    const route=path(layout.native.walkways?.length===0?points:points.map(p=>p.slice(0,2)));
    const stops=layout.crossings.flatMap(c=>{
      let nearest=Infinity,at=0;
      for(const segment of route.segments) {
        const dx=segment.to[0]-segment.from[0],dz=segment.to[1]-segment.from[1];
        const t=Math.max(0,Math.min(1,((c.center[0]-segment.from[0])*dx+(c.center[1]-segment.from[1])*dz)/(segment.span**2)));
        const gap=Math.hypot(c.center[0]-segment.from[0]-t*dx,c.center[1]-segment.from[1]-t*dz);
        if(gap<nearest){nearest=gap;at=segment.at+segment.span*t-4.3;}
      }
      return nearest<6&&at>0?[{crossing:c,at}]:[];
    });
    return {...route,stops};
  });
  streetRoutes.set(layout,routes);
  return routes;
}

export function nativeTracks(layout,scenario,seed,colors=['#83958a'],missionRoute) {
  const random=randomSource(seed^0x72d31),tracks=[];
  const district=layout.district;
  const inDistrict=([x,z])=>!district||x>=layout.bounds.x1&&x<=layout.bounds.x2&&z>=layout.bounds.z1&&z<=layout.bounds.z2;
  const motors=[];
  const usedStarts=[];
  for(const [i,route] of roadRoutes(layout).entries()) {
    const id='native-car-'+i;
    const stable=(Array.from(id).reduce((sum,ch,j)=>sum+(j+1)*ch.charCodeAt(0),0)+seed*17)>>>0;
    const catalog=layout.native.vehicleBlueprints;
    const vehicle=catalog?.[stable%catalog.length];
    const segments=route.segments.filter(segment=>inDistrict(segment.from));
    if(!segments.length)continue;
    const courteous=random()>.18,speed=3.1+random()*1.5;
    let initial;
    if(district) {
      const radius=(vehicle?.dimensions[1]??4.05)/2+.55;
      const first=Math.floor(random()*segments.length);
      const chosen=segments.slice(first).concat(segments.slice(0,first)).find(segment=>
        usedStarts.every(other=>distance(segment.from,other.point)>radius+other.radius)&&
        (!missionRoute||distance(segment.from,missionRoute.points[0])>radius+1));
      if(!chosen)continue;
      initial=chosen.at;
      usedStarts.push({point:chosen.from,radius});
    } else initial=random()*Math.min(route.length,100);
    motors.push({...route,id,kind:'car',color:colors[i%colors.length],courteous,
      ...(vehicle?{nativeBlueprint:vehicle.id,dimensions:vehicle.dimensions,footprintOffset:vehicle.footprintOffset}:{}),
      speed,initial,surfaceAt:layout.surfaceAt});
  }
  const queue=district&&scenario.queueSize&&motors.flatMap(track=>track.stops
    .filter(({crossing,at})=>crossing.mode==='signal'&&inDistrict(crossing.center)&&at>scenario.queueSize*8&&
      (!missionRoute||missionRoute.crossings.includes(crossing.id)))
    .map(stop=>({track,stop})))[0];
  if(queue) {
    const {track,stop}=queue;
    const gap=Math.max(6.7,(track.dimensions?.[1]??4.05)+1.1);
    for(let i=0;i<scenario.queueSize;i++) tracks.push({...track,id:track.id+'-queue-'+i,
      initial:stop.at-1-i*gap,leader:i?track.id+'-queue-'+(i-1):undefined});
  } else if(district) {
    tracks.push(...motors.slice(0,Math.max(4,Math.round(Math.min(1.5,scenario.density)*8))));
  } else tracks.push(...motors);
  const routes=district?layout.routes.map(route=>route.points):layout.native.walkingRoutes??[];
  const count=Math.min(40,Math.max(12,Math.round(14*scenario.density)));
  for(let i=0;i<count&&routes.length;i++) {
    const points=routes[Math.floor(random()*routes.length)].map(p=>p.slice(0,2));
    const route=path(i%2?points.toReversed():points);
    tracks.push({...route,id:'native-person-'+i,kind:'pedestrian',color:'#83958a',
      speed:.8+random()*.5,initial:random()*route.length,bounce:true,stops:[],surfaceAt:layout.surfaceAt});
  }
  return tracks;
}
