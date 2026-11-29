import { contains, distance, heading, intersects } from './math.mjs';

function lane(points) {
  let length=0;
  const segments=points.slice(1).map((to,i)=>{
    const from=points[i],span=distance(from,to),segment={from,to,at:length,span,yaw:heading(from,to)};
    length+=span;return segment;
  });
  return {segments,length};
}

// Encounter positions are sampled from the task's actual geometry. A rejected
// placement is reported, never silently spawned through a wall or over a curb.
export function encounterTracks(layout,route,scenario) {
  if(!scenario.social)return {tracks:[],placement:null};
  const clear=p=>layout.traversable?.(...p,.31)!==false&&
    !layout.colliders.some(o=>o.solid!==false&&intersects(o,...p,.32))&&
    !(layout.roadAt?layout.roadAt(...p):layout.roads.find(o=>contains(o,...p)));
  const candidates=[];
  for(let i=1;i<route.points.length;i++) {
    const a=route.points[i-1];let end=i,b=route.points[i],span=distance(a,b);
    // Native maps retain closely spaced vertices along the true sidewalk.
    // Merge only straight runs for encounter placement, preserving the route.
    while(end+1<route.points.length&&span<25) {
      const next=route.points[end+1],d=distance(b,next);
      if(!d||!span)break;
      const co=((b[0]-a[0])*(next[0]-b[0])+(b[1]-a[1])*(next[1]-b[1]))/(span*d);
      if(co<.995)break;
      end++;b=next;span=distance(a,b);
    }
    if(span<7)continue;
    const f=[(b[0]-a[0])/span,(b[1]-a[1])/span],n=[-f[1],f[0]];
    for(const t of [.4,.55,.7]) {
      const center=a.map((v,k)=>v+(b[k]-v)*t);
      const p=(along,side=0)=>center.map((v,k)=>v+f[k]*along+n[k]*side);
      if([-3,-1,0,1,3].every(d=>clear(p(d))))candidates.push({p,span,segment:i-1});
    }
  }
  const base=candidates.find(({p})=>[-1.1,1.1].every(s=>clear(p(0,s))))??candidates[0];
  if(!base)return {tracks:[],placement:{status:'unavailable',reason:'no-valid-walkway'}};
  let {p}=base;let selectedSegment=base.segment;const result=[];
  const add=(name,points,speed,groupId=-1,temperament='attentive',pauseAt)=>{
    const routePoints=points.filter((q,i)=>i===0||distance(q,points[i-1])>.05);
    if(routePoints.length<2||!routePoints.every(clear))return false;
    // Verify the whole path, including inside concave terrain boundaries.
    for(let i=1;i<routePoints.length;i++) {
      const a=routePoints[i-1],b=routePoints[i],steps=Math.ceil(distance(a,b)/.3);
      for(let j=0;j<=steps;j++)if(!clear(a.map((v,k)=>v+(b[k]-v)*j/steps)))return false;
    }
    result.push({...lane(routePoints),id:'social-'+name,kind:'pedestrian',color:'#83958a',
      speed,initial:0,bounce:true,stops:[],surfaceAt:layout.surfaceAt,groupId,temperament,pauseAt});return true;
  };
  switch(scenario.encounter) {
    case 'head-on':add('opposing',[p(3.0,.08),p(-3.0,.08)],1.15);break;
    case 'overtake':add('slow',[p(-1.8,.15),p(4,.15)],.48);break;
    case 'cross-flow':
      if(!add('cross-a',[p(0,1.4),p(0,-1.4)],.95))add('cross-a',[p(1,.65),p(-1,-.65)],.95);
      if(!add('cross-b',[p(1,-1.4),p(1,1.4)],1.1))add('cross-b',[p(1,-.65),p(-1,.65)],1.1);break;
    case 'group':
      add('group-a',[p(2.5,-.46),p(-3,-.46)],.88,1);
      add('group-b',[p(2.5,.46),p(-3,.46)],.88,1);break;
    case 'queue':
      for(let i=0;i<3;i++)add('queue-'+i,[p(i*.85,.65),p(i*.85+.12,.65)],.04,2,'distracted');break;
    case 'occlusion': {
      // Require an existing occluder between the robot's entry and the spawn.
      const start=route.points[0];
      outer:for(const candidate of candidates) {
        p=candidate.p;
        const options=[1,2,3].flatMap(along=>[1.4,-1.4,2,-2,3,-3,4,-4].map(side=>p(along,side)));
        for(const spawn of options) {
          if(!clear(spawn)||!layout.colliders.some(o=>o.height>.7&&
            Array.from({length:40},(_,i)=>(i+1)/41).some(t=>contains(o,
              start[0]+(spawn[0]-start[0])*t,start[1]+(spawn[1]-start[1])*t))))continue;
          for(const via of [p(0),p(0,.8),p(0,-.8)])
            if(add('emerging',[spawn,via,p(-2)],1.2,-1,'distracted')){selectedSegment=candidate.segment;break outer;}
        }
      }
      break;
    }
    case 'signal':case 'yield':
      add('crossing-companion',[p(-2,.7),p(3,.7)],.82);break;
    case 'merge':
      add('through',[p(-3,-.4),p(4,-.4)],.92);
      add('joining',[p(-1,1.15),p(1,.36),p(4,.36)],1.12);break;
    case 'stop-resume':
      add('pausing',[p(-2,.08),p(.5,.08),p(4,.08)],.9,-1,'attentive',p(.5,.08));break;
    case 'bidirectional':
      for(const offset of [0,1.4]) {
        add('forward-'+offset,[p(-3+offset,-.65),p(4,-.65)],1.02);
        add('reverse-'+offset,[p(3-offset,.65),p(-4,.65)],1.14);
      }
      break;
  }
  return {tracks:result,placement:{status:result.length?'placed':'unavailable',
    segment:selectedSegment,participants:result.length,kind:scenario.encounter,
    ...(result.length?{}:{reason:'required-geometry-not-present'})}};
}
