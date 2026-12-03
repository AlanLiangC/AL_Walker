import { areaDistance, clamp, distance, heading, intersects, lerp, randomSource } from './math.mjs';
import { socialTraffic } from './social-navigation.mjs';
import { encounterTracks } from './social-encounters.mjs';
import { nativeTracks } from './native-city-traffic.mjs';
import { trafficBox } from './traffic.mjs';

export const trafficPalette=['#c58758','#7e9bb1','#83958a','#d4c8b1','#ae776e','#8591a7'];
const palette=trafficPalette;
const center=c=>[(c.x1+c.x2)/2,(c.z1+c.z2)/2];
const streamOffsets=[-3,-2,-1,0,1,2,3];

export function urbanSignal(time,crossing,phase=0) {
  if (crossing.mode==='yield') return { state:'yield',remaining:null };
  if (crossing.mode==='stop') return { state:'full-stop',remaining:null };
  const period=crossing.mode==='guard' ? 31 : 36;
  const open=crossing.mode==='guard' ? 12 : 15;
  const t=(time+phase+crossing.phase)%period;
  if (t<open) return { state:'walk',remaining:open-t };
  return { state:'stop',remaining:period-t };
}

export function crossingYieldTime(time,crossing,phase) {
  if (!['signal','guard'].includes(crossing.mode)) return false;
  const period=crossing.mode==='guard'?31:36;
  const open=crossing.mode==='guard'?12:15;
  const t=(time+phase+crossing.phase)%period;
  return t<open+4 || t>period-3;
}

function motors(layout,episode,scenario,rand) {
  const result=[];
  for (const road of layout.roads) {
    const axis=road.axis==='h'?0:1;
    const small=axis===0?layout.bounds.x1:layout.bounds.z1;
    const large=axis===0?layout.bounds.x2:layout.bounds.z2;
    const entries=layout.crossings.filter(c=>c.road===road.id);
    const laneOffset=road.medianWidth?road.width*.295:road.width*.25;
    const runs=[-1,1].map(dir=>[dir,road.center+dir*laneOffset,'car']);
    if (road.cycle) {
      const cycleCenter=axis===0?(road.cycle.z1+road.cycle.z2)/2:(road.cycle.x1+road.cycle.x2)/2;
      runs.push([1,cycleCenter,'bike']);
      if (scenario.density>=1.2) runs.push([-1,cycleCenter,'bike']);
    }
    for (const [dir,lane,kind] of runs) {
      const start=dir===1?small-8:large+8;
      const length=large-small+16;
      const vanChance=['transit','works'].includes(layout.family.facility)||layout.family.id==='depot'||episode.scenario==='courier'?.45:.72;
      const vehicle=kind==='car'&&rand()>vanChance?'van':kind;
      const gap=vehicle==='van'?5.5:vehicle==='bike'?3.2:5.1;
      const stops=entries.map(crossing => {
        const progress=(center(crossing)[axis]-start)*dir;
        return { crossing,at:progress-gap,cleared:progress+gap };
      });
      const speed=(vehicle==='bike'?3.1:layout.family.edge==='narrow'?3.8:5.2)*(.87+rand()*.27);
      const track={ id:'line-'+road.id+'-'+result.length,kind:vehicle,axis,start,dir,lane,length,speed,stops,
        color:palette[result.length%palette.length],initial:rand()*Math.min(22,length*.22),gap,courteous:rand()>.18 };
      if (scenario.queueSize&&vehicle!=='bike') {
        const count=scenario.queueSize;
        const key=track.id;
        for (let n=0;n<count;n++) result.push({
          ...track,id:key+'-queue-'+n,leader:key+'-queue-'+(n+1)%count,
          initial:(track.initial+n*length/count)%length,
          color:palette[(n+result.length)%palette.length],speed:speed*(.66+rand()*.31),
        });
        continue;
      }
      result.push(track);
      if (scenario.density*layout.variant.traffic>1.34 && vehicle!=='bike') {
        result.push({ ...track,id:track.id+'-following',leader:track.id,initial:track.initial-length*.27,
          color:palette[(result.length+2)%palette.length],speed:speed*.89 });
      }
    }
  }
  return result;
}

function walkers(layout,scenario,rand) {
  const paths=layout.edges.filter(e=>{
    if (e.crossing) return false;
    const a=layout.nodes[e.from],b=layout.nodes[e.to];
    return distance([a.x,a.z],[b.x,b.z])>=9.5;
  });
  const baseCount=layout.family.edge==='crowd'?8:layout.family.edge==='shared'?6:5;
  const count=Math.min(paths.length,Math.round(baseCount*Math.min(scenario.density,2.2)));
  const result=[];
  const sideDistance=scenario.crowd?1.20:1.26;
  let nextGroup=100;
  for (let i=0;i<count&&paths.length;i++) {
    const fromIndex=Math.floor(rand()*paths.length);
    const [edge]=paths.splice(fromIndex,1);
    const a=layout.nodes[edge.from],b=layout.nodes[edge.to];
    const axis=Math.abs(a.x-b.x)<1e-6?1:0;
    const sharedBike=['shared','park'].includes(layout.family.edge)&&!edge.alley&&i===0;
    const kind=sharedBike ? 'bike' : 'pedestrian';
    const dir=i%2===0?1:-1;
    const side=edge.alley?1.12:(kind==='bike'?1.35:sideDistance);
    const lane=(axis===0?a.z:a.x)+(i%2===0?1:-1)*side;
    const rawLo=Math.min(axis===0?a.x:a.z,axis===0?b.x:b.z);
    const rawHi=Math.max(axis===0?a.x:a.z,axis===0?b.x:b.z);
    const pad=Math.min(3.2,(rawHi-rawLo)*.20);
    const lo=rawLo+pad, hi=rawHi-pad;
    const length=hi-lo;
    if (length<2.2) continue;
    const initial=rand()*length;
    const speed=(kind==='bike'?2.45:.84)+rand()*.44;
    const isPair=kind==='pedestrian'&&!edge.alley&&(i%4===1);
    const groupId=isPair?nextGroup++:-1;
    result.push({ id:'walk-'+i,kind,axis,start:dir===1?lo:hi,dir,lane,length,initial,groupId,
      keepRight:true,color:palette[(i+3)%palette.length],speed,stops:[],bounce:true });
    if (isPair&&length>3.2) {
      result.push({ id:'walk-'+i+'-pair',kind:'pedestrian',axis,start:dir===1?lo:hi,dir,lane,length,
        initial:clamp(initial+.85,0,length-.1),groupId,keepRight:true,
        color:palette[(i+4)%palette.length],speed,stops:[],bounce:true });
    }
  }
  return result;
}

function crossingStreams(layout,route,count,random) {
  const result=[];
  for (let i=1;i<route.points.length&&result.length<count*streamOffsets.length;i++) {
    const [x1,z1]=route.points[i-1],[x2,z2]=route.points[i];
    const alongX=z1===z2,x=(x1+x2)/2,z=(z1+z2)/2;
    const centerLine=alongX?x:z;
    const base=alongX?z:x;
    if (layout.roads.some(r=>x>r.x1-3&&x<r.x2+3&&z>r.z1-3&&z<r.z2+3)) continue;
    const safe=streamOffsets.every(offset=>[-2.15,-1,0,1,2.15].every(side=>
      !layout.colliders.some(c=>intersects(c,alongX?x+offset:x+side,alongX?z+side:z+offset,.41))));
    if (!safe) continue;
    const group=result.length/streamOffsets.length;
    streamOffsets.forEach((offset,j)=>{
      const dir=(j+i)%2===0?1:-1;
      const rest=1.2+random()*2.4;
      const initial=j%3===0 ? .3+random()*.88 : -(j%3)*rest;
      const lane=centerLine+offset+(random()-.5)*.24;
      result.push({ id:'flow-'+group+'-'+j,kind:'pedestrian',axis:alongX?1:0,
        start:base-dir*2.15,lane,dir,length:4.30,bounce:true,stream:true,
        initial,rest,stops:[],color:palette[(group+j)%palette.length],speed:.78+random()*.40 });
    });
  }
  return result;
}

function motionPath(points,lateral=0) {
  const lane=points.map(([x,z],i)=>{
    const [a,b]=points[Math.max(0,i-1)],[p,q]=points[Math.min(i+1,points.length-1)];
    const length=Math.hypot(p-a,q-b);
    return [x-(q-b)*lateral/length,z+(p-a)*lateral/length];
  });
  let length=0;
  const segments=lane.slice(1).map((to,i)=>{
    const from=lane[i],span=distance(from,to);
    const segment={from,to,at:length,span,yaw:heading(from,to)};
    length+=span;
    return segment;
  });
  return {segments,length};
}

function pathDistance(segments,point) {
  let at=0,nearest=Infinity;
  for (const {from,to,at:start,span} of segments) {
    const dx=to[0]-from[0],dz=to[1]-from[1];
    const ratio=clamp(((point[0]-from[0])*dx+(point[1]-from[1])*dz)/(span*span),0,1);
    const gap=distance(point,[lerp(from[0],to[0],ratio),lerp(from[1],to[1],ratio)]);
    if (gap<nearest) {
      at=start+span*ratio;
      nearest=gap;
    }
  }
  return at;
}

function authoredTracks(layout,scenario,rand) {
  const road=layout.roads[0];
  const motors=[false,true].flatMap((reverse,lane)=>{
    const track=motionPath(reverse?road.path.toReversed():road.path,1.36);
    const count=scenario.queueSize??Math.max(2,Math.round(scenario.density*2.05));
    const stops=layout.crossings.map(crossing=>({
      crossing,at:pathDistance(track.segments,crossing.center)-4.5,
    }));
    return Array.from({length:count},(_,i)=>({
      ...track,id:'curve-'+lane+'-'+i,leader:'curve-'+lane+'-'+((i+1)%count),
      kind:i%4===3?'van':'car',color:palette[(i+lane*2)%palette.length],
      speed:3.65+rand()*.8,initial:track.length*(i+.26+lane*.17)/count,courteous:rand()>.18,
      stops,surfaceAt:layout.surfaceAt,
    }));
  });
  const plazas=[
    [[-21.0,-.4],[-23.0,-6.0],[-19.8,-10.0]],
    [[-22.1,1.1],[-19.8,3.4]],
    [[23.2,16.6],[29.1,18.7],[31.5,19.9]],
    [[5.5,24.1],[9.8,25.8],[14.6,27.4]],
  ];
  const walkers=plazas.map((points,i)=>{
    const lane=motionPath(points);
    return {...lane,id:'bistro-walk-'+i,kind:'pedestrian',color:palette[i],
      speed:.82+rand()*.32,initial:rand()*lane.length,bounce:true,stops:[],surfaceAt:layout.surfaceAt};
  });
  return [...motors,...walkers];
}

function place(track,progress,speed) {
  const offset=track.bounce&&progress>track.length ? track.length*2-progress : track.stream?Math.max(0,progress):progress;
  if (track.segments) {
    let start=0,end=track.segments.length;
    while(end-start>1) {
      const mid=(start+end)>>>1;
      if(offset>=track.segments[mid].at)start=mid;
      else end=mid;
    }
    const segment=track.segments[start];
    const ratio=clamp((offset-segment.at)/segment.span,0,1);
    const x=lerp(segment.from[0],segment.to[0],ratio),z=lerp(segment.from[1],segment.to[1],ratio);
    const y=segment.from.length===3?lerp(segment.from[2],segment.to[2],ratio):track.surfaceAt(x,z);
    return {id:track.id,kind:track.kind,color:track.color,x,z,y,
      ...(track.dimensions?{dimensions:track.dimensions,footprintOffset:track.footprintOffset,nativeBlueprint:track.nativeBlueprint}:{}),
      yaw:segment.yaw+(track.bounce&&progress>track.length?Math.PI:0),progress,speed};
  }
  const distanceAlong=track.start+track.dir*offset;
  const dir=track.bounce&&progress>track.length?-track.dir:track.dir;
  const [x,z]=track.axis===0?[distanceAlong,track.lane]:[track.lane,distanceAlong];
  return { id:track.id,kind:track.kind,color:track.color,x,z,y:0,
    yaw:track.axis===0?dir*Math.PI/2:dir===1?Math.PI:0,progress,speed };
}

function distanceToArea(player,area) {
  return areaDistance(area,player.x,player.z);
}

export function urbanTraffic(layout,episode,scenario,seed,phase,route) {
  const rand=randomSource(seed^0x8cffc7);
  const tracks=layout.native?nativeTracks(layout,scenario,seed,palette,route):layout.authored?authoredTracks(layout,scenario,rand):
    [...motors(layout,episode,scenario,rand),...walkers(layout,scenario,rand),
      ...crossingStreams(layout,route,scenario.streams??0,rand)];
  const encounter=encounterTracks(layout,route,scenario);
  tracks.push(...encounter.tracks);
  // Ensure medium/hard/extreme non-social episodes also have realistic on-route dynamic pedestrians
  // so policies cannot ace tasks by blindly following an empty sidewalk.
  if (!scenario.social && ['medium','hard','extreme'].includes(episode.difficulty)) {
    const ambientKinds=['head-on','overtake','bottleneck','sidewalk-detour','group'];
    const pickKind=ambientKinds[(seed>>>3)%ambientKinds.length];
    const ambient=encounterTracks(layout,route,{social:true,encounter:pickKind});
    const startPt=route.points[0];
    for (const tr of ambient.tracks) {
      const p0=tr.segments?.[0]?.from;
      if (p0 && distance(p0,startPt)<5.5) continue;
      tracks.push({...tr,id:'ambient-'+tr.id});
    }
  }
  const indexes=new Map(tracks.map((track,i)=>[track.id,i]));
  const base={
    ...(scenario.social?{socialEncounter:encounter.placement}:{}),
    population:{
      pedestrians:tracks.filter(t=>t.kind==='pedestrian').length,
      vehicles:tracks.filter(t=>t.kind==='car'||t.kind==='van').length,
      cyclists:tracks.filter(t=>t.kind==='bike').length,
      pedestrianStreams:tracks.filter(t=>t.stream).length/streamOffsets.length,
    },
    createTraffic:()=>tracks.map(t=>place(t,t.initial,t.initial>=0?t.speed:0)),
    advanceTraffic:(actors,player,time,dt,domain)=>actors.map((actor,index)=>{
      const track=tracks[index];
      let speed=track.speed*(1-domain.wet*.20);
      if(!track.bounce)speed=Math.min(speed,Math.max(0,actor.speed)+1.8*dt);
      let next=actor.progress+speed*dt;
      if (track.bounce) {
        if (track.stream&&next>0&&!domain.socialNavigation) {
          const along=track.axis===0?player.x:player.z;
          const lateral=track.axis===0?player.z:player.x;
          const ahead=along-(track.axis===0?actor.x:actor.z);
          const direction=actor.progress>track.length?-track.dir:track.dir;
          if (direction*ahead>0&&direction*ahead<1.16&&Math.abs(lateral-track.lane)<.89) next=actor.progress;
        }
        if (next>=track.length*2) next=track.stream?-track.rest:next-track.length*2;
      } else {
        for (const {crossing,at} of track.stops) {
          if (actor.progress>at+1e-6) continue;
          const distance=distanceToArea(player,crossing);
          const nearby=containsCrossing(crossing,player)||
            (['yield','stop'].includes(crossing.mode)&&track.courteous!==false&&distance<1.35);
          const pedestrian=actors.some(other=>other.kind==='pedestrian'&&distanceToArea(other,crossing)<.6);
          if (nearby||pedestrian||crossingYieldTime(time,crossing,phase)) {
            speed=Math.min(speed,Math.sqrt(Math.max(0,2*3.8*(at-actor.progress))));
            next=Math.min(actor.progress+speed*dt,at);
          }
        }
        if (track.leader) {
          const leader=actors[indexes.get(track.leader)];
          const ahead=(leader.progress-actor.progress+track.length)%track.length;
          if (ahead<7.2 && leader.progress>=0) next=Math.min(next,actor.progress+Math.max(0,ahead-5.9));
        }
        if(layout.native) {
          // Routes may share a lane. Follow physical vehicles even when their
          // route IDs differ, so queues cannot collapse onto one stop point.
          const own=trafficBox(actor,true),fx=Math.sin(actor.yaw),fz=-Math.cos(actor.yaw);
          const cx=(own.x1+own.x2)/2,cz=(own.z1+own.z2)/2;
          for(const other of actors) {
            if(other.id===actor.id||!['car','van'].includes(other.kind)||Math.cos(actor.yaw-other.yaw)<.7)continue;
            const box=trafficBox(other,true),dx=(box.x1+box.x2)/2-cx,dz=(box.z1+box.z2)/2-cz;
            const along=dx*fx+dz*fz,side=Math.abs(dx*fz-dz*fx);
            if(along<=0||along>18||side>((actor.dimensions?.[0]??1.85)+(other.dimensions?.[0]??1.85))/2+.15)continue;
            const gap=Math.max(0,along-((actor.dimensions?.[1]??4.05)+(other.dimensions?.[1]??4.05))/2-.5);
            const allowed=Math.min(gap/1.2+other.speed,Math.sqrt(2*3.8*gap));
            next=Math.min(next,actor.progress+allowed*dt);
          }
        }
        if (next>track.length) next-=track.length;
        const [fx,fz]=[Math.sin(actor.yaw),-Math.cos(actor.yaw)];
        const latBuf=track.kind==='van'?2.15:track.kind==='bike'?1.35:2.05;
        const stopBuf=track.kind==='van'?3.25:track.kind==='bike'?1.70:2.90;
        for(const other of [player,...actors.filter(a=>a.kind==='pedestrian')]) {
          const dx=other.x-actor.x,dz=other.z-actor.z;
          const ahead=dx*fx+dz*fz,lateral=Math.abs(dx*fz-dz*fx);
          if(ahead>0&&ahead<5.5+speed*1.45&&lateral<latBuf) {
            const clearance=Math.max(0,ahead-stopBuf);
            next=Math.min(next,actor.progress+Math.min(speed,Math.sqrt(2*4.5*clearance))*dt);
          }
        }
      }
      const period=track.length*(track.bounce?2:1);
      const traveled=track.stream ? Math.max(0,Math.max(0,next)-Math.max(0,actor.progress))
        : Math.max(0,next-actor.progress+(next<actor.progress-1e-5?period:0));
      return place(track,next,traveled/dt);
    }),
  };
  const plans=new Map(tracks.filter(t=>t.kind==='pedestrian').map(t=>{
    let points;
    if(t.segments) {
      points=[t.segments[0].from,...t.segments.map(s=>s.to)];
      if(t.bounce)points=[...points,...points.slice(1,-1).toReversed()];
    } else {
      const p=offset=>t.axis===0?[t.start+t.dir*offset,t.lane]:[t.lane,t.start+t.dir*offset];
      points=[p(0),p(t.length)];
    }
    return [t.id,{points,speed:t.speed,groupId:t.groupId,temperament:t.temperament,pauseAt:t.pauseAt,
      keepRight:t.keepRight,uturnAt:t.uturnAt,stationary:t.stationary,facePoint:t.facePoint}];
  }));
  return socialTraffic(base,layout,seed,(time,crossing)=>urbanSignal(time,crossing,phase),plans);
}

function containsCrossing(crossing,actor) {
  return areaDistance(crossing,actor.x,actor.z)<.35;
}

export function trafficThreat(player,actors,range=2.5) {
  const yaw=player.yaw+(player.speed<0?Math.PI:0);
  const f=[Math.sin(yaw),-Math.cos(yaw)];
  return actors.some(actor=>{
    if (actor.kind!=='pedestrian'&&actor.kind!=='bike') return false;
    const dx=actor.x-player.x,dz=actor.z-player.z;
    return dx*f[0]+dz*f[1]>.06 && Math.abs(dx*f[1]-dz*f[0])<.95 && distance([0,0],[dx,dz])<range;
  });
}
