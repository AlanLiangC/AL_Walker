import { contains, distance, heading, intersects } from './math.mjs';

export const encounterColors={pedestrian:'#83958a',bike:'#d29461'};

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
  const add=(name,points,speed,groupId=-1,temperament='attentive',pauseAt,extra={})=>{
    const routePoints=points.filter((q,i)=>i===0||distance(q,points[i-1])>.05);
    if(routePoints.length<2||!routePoints.every(clear))return false;
    // Verify the whole path, including inside concave terrain boundaries.
    for(let i=1;i<routePoints.length;i++) {
      const a=routePoints[i-1],b=routePoints[i],steps=Math.ceil(distance(a,b)/.3);
      for(let j=0;j<=steps;j++)if(!clear(a.map((v,k)=>v+(b[k]-v)*j/steps)))return false;
    }
    const kind=extra.kind??'pedestrian';
    result.push({...lane(routePoints),id:'social-'+name,kind,
      color:encounterColors[kind],
      speed,initial:0,bounce:true,stops:[],surfaceAt:layout.surfaceAt,
      groupId,temperament,pauseAt,...extra});return true;
  };
  switch(scenario.encounter) {
    case 'head-on':add('opposing',[p(3.0,.08),p(-3.0,.08)],1.15,-1,'attentive',undefined,{keepRight:true});break;
    case 'overtake':add('slow',[p(-1.8,.15),p(4,.15)],.48,-1,'distracted');break;
    case 'cross-flow':
      if(!add('cross-a',[p(0,1.4),p(0,-1.4)],.95))add('cross-a',[p(1,.65),p(-1,-.65)],.95);
      if(!add('cross-b',[p(1,-1.4),p(1,1.4)],1.1))add('cross-b',[p(1,-.65),p(-1,.65)],1.1);break;
    case 'group':
      add('group-a',[p(2.5,-.46),p(-3,-.46)],.88,1);
      add('group-b',[p(2.5,.46),p(-3,.46)],.88,1);break;
    case 'queue':
      for(let i=0;i<3;i++) {
        if(!add('queue-'+i,[p(i*.85,.65),p(i*.85+.12,.65)],.04,2,'distracted',undefined,{stationary:true,facePoint:p(3.2,.65)})) {
          add('queue-'+i,[p(i*.85,.25),p(i*.85+.12,.25)],.04,2,'distracted',undefined,{stationary:true,facePoint:p(3.2,.25)});
        }
      }
      break;
    case 'occlusion': {
      // Require an existing occluder (building corner, parked van, shelter, kiosk, barrier) between entry and spawn.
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
    case 'signal':case 'yield':case 'stop':
      if(!add('crossing-companion',[p(-2,.7),p(3,.7)],.82))add('crossing-companion',[p(-2,.35),p(3,.35)],.82);
      break;
    case 'guard':
      add('student-a',[p(2.4,-.42),p(-2.8,-.42)],.86,5);
      add('student-b',[p(2.4,.42),p(-2.8,.42)],.86,5);
      break;
    case 'merge':
      add('through',[p(-3,-.4),p(4,-.4)],.92);
      if(!add('joining',[p(-1,1.15),p(1,.36),p(4,.36)],1.12))add('joining',[p(-1,.65),p(1,.28),p(4,.28)],1.12);
      break;
    case 'stop-resume':
      add('pausing',[p(-2,.08),p(.5,.08),p(4,.08)],.9,-1,'attentive',p(.5,.08));break;
    case 'bidirectional':
      for(const offset of [0,1.4]) {
        if(!add('forward-'+offset,[p(-3+offset,-.65),p(4,-.65)],1.02,-1,'attentive',undefined,{keepRight:true})) {
          add('forward-'+offset,[p(-3+offset,-.38),p(4,-.38)],1.02,-1,'attentive',undefined,{keepRight:true});
        }
        if(!add('reverse-'+offset,[p(3-offset,.65),p(-4,.65)],1.14,-1,'attentive',undefined,{keepRight:true})) {
          add('reverse-'+offset,[p(3-offset,.38),p(-4,.38)],1.14,-1,'attentive',undefined,{keepRight:true});
        }
      }
      break;
    case 'chat-circle': {
      // Stationary 3-person conversational O-space circle; robot must route around without cutting through.
      let placed=false;
      for (const side of [.58,-.58,.25,-.25,0]) {
        const c=p(.6,side);
        const members=[[p(.05,side-.38),p(.15,side-.38)],[p(.05,side+.38),p(.15,side+.38)],[p(1.15,side),p(1.05,side)]];
        if (members.every(([a,b])=>clear(a)&&clear(b))) {
          members.forEach(([a,b],i)=>add('chat-'+i,[a,b],.02,3,'attentive',undefined,{stationary:true,facePoint:c}));
          placed=true;break;
        }
      }
      if (!placed) {
        const c=p(.8,0);
        for (const [i,along] of [-.1,.65,1.4].entries()) {
          add('chat-'+i,[p(along,.12),p(along+.1,.12)],.02,3,'attentive',undefined,{stationary:true,facePoint:c});
        }
      }
      break;
    }
    case 'hesitate-uturn':
      // Distracted walker ahead pauses and makes a sudden U-turn back toward the robot.
      add('uturner',[p(-1.6,.12),p(1.2,.12),p(3.8,.12)],.96,-1,'distracted',undefined,{uturnAt:p(1.2,.12)});
      break;
    case 'bottleneck':
      // Staggered narrow-corridor counter-flow requiring keep-right / alternating yield.
      add('pinch-a',[p(3.1,-.32),p(-3.1,-.32)],1.08,-1,'attentive',undefined,{keepRight:true});
      add('pinch-b',[p(1.4,.36),p(-3.4,.36)],.94,-1,'reserved',undefined,{keepRight:true});
      break;
    case 'cyclist-pass': {
      // Active cyclist riding along shared/curbside path + optional nearby pedestrian.
      let bikePlaced=false;
      for (const side of [.82,-.82,.62,-.62,.42,-.42]) {
        if (add('cyclist',[p(3.2,side),p(-3.2,side)],2.45,-1,'attentive',undefined,{kind:'bike'})) {
          bikePlaced=true;
          add('shared-walker',[p(-2.2,-side*.6),p(3.0,-side*.6)],.82);
          break;
        }
      }
      if (!bikePlaced) add('cyclist',[p(3.0,0),p(-3.0,0)],2.2,-1,'attentive',undefined,{kind:'bike'});
      break;
    }
    case 'cafe-line': {
      // Storefront / cafe queue + slow distracted passerby narrowing the sidewalk.
      let side=.72;
      if (![0,.82].every(d=>clear(p(d,side)))) side=clear(p(0,-.72))&&clear(p(.82,-.72))?-.72:.36;
      add('cafe-q0',[p(0,side),p(.12,side)],.03,4,'distracted',undefined,{stationary:true,facePoint:p(2,side)});
      add('cafe-q1',[p(.82,side),p(.94,side)],.03,4,'distracted',undefined,{stationary:true,facePoint:p(2,side)});
      if(!add('cafe-slow',[p(-2.4,-side*.35),p(3.4,-side*.35)],.54,-1,'distracted')) {
        add('cafe-slow',[p(-2.4,0),p(3.4,0)],.54,-1,'distracted');
      }
      break;
    }
    case 'jaywalk-trap': {
      // Pedestrians walking legally toward/along the sidewalk + oncoming passerby near crossing
      if(!add('legal-guide',[p(-2.5,.45),p(3.5,.45)],.92)) add('legal-guide',[p(-2,.2),p(3,.2)],.92);
      add('curb-opposing',[p(3.2,-.42),p(-2.8,-.42)],1.05,-1,'attentive',undefined,{keepRight:true});
      break;
    }
    case 'sidewalk-detour': {
      // Distracted slow pedestrian + oncoming walker creating dynamic pinch around sidewalk clutter
      add('detour-slow',[p(-2.0,.22),p(3.6,.22)],.50,-1,'distracted');
      if(!add('detour-opp',[p(3.4,-.48),p(-2.6,-.48)],1.08,-1,'attentive',undefined,{keepRight:true})) {
        add('detour-opp',[p(3.0,-.25),p(-2.2,-.25)],1.08,-1,'attentive',undefined,{keepRight:true});
      }
      break;
    }
    case 'mixed-rush': {
      // High-complexity mixed traffic: oncoming pair + shared-path cyclist
      add('rush-a',[p(3.0,-.44),p(-3.2,-.44)],1.06,6,'attentive',undefined,{keepRight:true});
      add('rush-b',[p(3.0,.44),p(-3.2,.44)],1.02,6,'attentive',undefined,{keepRight:true});
      for (const side of [.78,-.78,.52,-.52]) {
        if (add('rush-bike',[p(-2.8,side),p(3.4,side)],2.35,-1,'attentive',undefined,{kind:'bike'})) break;
      }
      break;
    }
    case 'night-glare': {
      // Low-visibility stationary conversation duo + opposing distracted walker
      const c=p(.5,.45);
      if (!add('night-chat-0',[p(.1,.22),p(.2,.22)],.02,7,'attentive',undefined,{stationary:true,facePoint:c})) {
        add('night-chat-0',[p(.1,.1),p(.2,.1)],.02,7,'attentive',undefined,{stationary:true,facePoint:c});
      }
      add('night-chat-1',[p(.9,.22),p(.8,.22)],.02,7,'attentive',undefined,{stationary:true,facePoint:c});
      add('night-opp',[p(3.2,-.35),p(-3.0,-.35)],1.12,-1,'distracted');
      break;
    }
  }
  return {tracks:result,placement:{status:result.length?'placed':'unavailable',
    segment:selectedSegment,participants:result.length,kind:scenario.encounter,
    ...(result.length?{}:{reason:'required-geometry-not-present'})}};
}
