// Social-force terms adapted from lightsfm (BSD-3-Clause), Service Robotics Lab.
// See assets/visual/licenses/lightsfm-BSD-3-Clause.txt for the original notice.
// Goal management, perception, velocity search and contact constraints are CityNav.
import { areaDistance, clamp, contains, distance, forward, heading, intersects, randomSource, wrap } from './math.mjs';
import { trafficBox } from './traffic.mjs';

export const socialVersion='citynav-social-v3';
const bodyRadius=.29;
const length=v=>Math.hypot(v[0],v[1]);
const unit=v=>{const d=length(v);return d>1e-9?v.map(x=>x/d):[0,0];};
const dot=(a,b)=>a[0]*b[0]+a[1]*b[1];
const position=a=>[a.x,a.z];
const velocity=a=>a.social?[a.social.vx,a.social.vz]:forward(a.yaw).map(n=>n*(a.speed??0));
const temperaments=['attentive','attentive','attentive','reserved','distracted','curious'];
const staticCache=new WeakMap();

function staticNear(layout,x,z,r=1.2) {
  let grid=staticCache.get(layout);
  if(!grid) {
    grid=new Map();
    for(const area of layout.colliders)for(let i=Math.floor(area.x1/4);i<=Math.floor(area.x2/4);i++)
      for(let j=Math.floor(area.z1/4);j<=Math.floor(area.z2/4);j++) {
        const key=i+','+j;if(!grid.has(key))grid.set(key,[]);grid.get(key).push(area);
      }
    staticCache.set(layout,grid);
  }
  const areas=new Set();
  for(let i=Math.floor((x-r)/4);i<=Math.floor((x+r)/4);i++)
    for(let j=Math.floor((z-r)/4);j<=Math.floor((z+r)/4);j++)
      for(const area of grid.get(i+','+j)??[])
        if(x+r>area.x1&&x-r<area.x2&&z+r>area.z1&&z-r<area.z2)areas.add(area);
  return [...areas];
}

class Neighborhood {
  constructor(items,cell=4) {
    this.cell=cell;this.bins=new Map();
    for(const item of items) {
      const key=this.key(item.x,item.z);
      if(!this.bins.has(key))this.bins.set(key,[]);
      this.bins.get(key).push(item);
    }
  }
  key(x,z){return Math.floor(x/this.cell)+','+Math.floor(z/this.cell);}
  near(x,z,r=5) {
    const result=[];
    for(let i=Math.floor((x-r)/this.cell);i<=Math.floor((x+r)/this.cell);i++)
      for(let j=Math.floor((z-r)/this.cell);j<=Math.floor((z+r)/this.cell);j++)
        for(const item of this.bins.get(i+','+j)??[])
          if(Math.hypot(item.x-x,item.z-z)<r)result.push(item);
    return result;
  }
}

function nearestBoundary(area,x,z) {
  if(!area.polygon) {
    if(!contains(area,x,z))return [clamp(x,area.x1,area.x2),clamp(z,area.z1,area.z2)];
    return [[area.x1,z],[area.x2,z],[x,area.z1],[x,area.z2]]
      .sort((a,b)=>distance(a,[x,z])-distance(b,[x,z]))[0];
  }
  let best=null,gap=Infinity;
  for(let i=0;i<area.polygon.length;i++) {
    const a=area.polygon[i],b=area.polygon[(i+1)%area.polygon.length];
    const dx=b[0]-a[0],dz=b[1]-a[1],t=clamp(((x-a[0])*dx+(z-a[1])*dz)/(dx*dx+dz*dz||1),0,1);
    const q=[a[0]+t*dx,a[1]+t*dz],d=distance(q,[x,z]);
    if(d<gap){best=q;gap=d;}
  }
  return best;
}

// The robot is perceived through a limited field of view and static occluders.
function visible(actor,robot,obstacles) {
  const dx=robot.x-actor.x,dz=robot.z-actor.z,d=Math.hypot(dx,dz);
  if(d>7.5)return false;
  if(d>1.15&&dot(unit([dx,dz]),forward(actor.yaw))<-.35)return false;
  const steps=Math.ceil(d/.30);
  for(let i=1;i<steps;i++) {
    const t=i/steps;
    if(obstacles.some(o=>o.height>.65&&contains(o,actor.x+dx*t,actor.z+dz*t)))return false;
  }
  return true;
}

function socialForce(actor,others) {
  const me=position(actor),v=velocity(actor),force=[0,0];
  const myDir=forward(actor.yaw), myRight=[-myDir[1],myDir[0]];
  for(const other of others) {
    if(other.id===actor.id)continue;
    const diff=[other.x-me[0],other.z-me[1]],d=length(diff);
    if(d<1e-6||d>5.5)continue;
    const e=unit(diff),ov=velocity(other),dv=[v[0]-ov[0],v[1]-ov[1]];
    const interaction=[2*dv[0]+e[0],2*dv[1]+e[1]],b=Math.max(.05,.35*length(interaction));
    const t=unit(interaction),theta=wrap(Math.atan2(e[1],e[0])-Math.atan2(t[1],t[0]));
    const sign=theta<0?-1:1;
    const fv=-Math.exp(-d/b-(3*b*theta)**2);
    const fa=-sign*Math.exp(-d/b-(2*b*theta)**2);
    const factor=other.kind==='robot'?(actor.social.temperament==='reserved'?5:3.2):2.1;
    force[0]+=factor*(fv*t[0]-fa*t[1]);
    force[1]+=factor*(fv*t[1]+fa*t[0]);
    // Keep-right social passing norm when meeting an oncoming moving pedestrian or robot head-on.
    if(d<4.0&&dot(e,myDir)>.35&&length(ov)>.25) {
      const otherDir=unit(ov);
      if(dot(myDir,otherDir)<-.45) {
        const bias=(actor.social.keepRight?1.4:.75)*Math.exp(-d/2.2);
        force[0]+=myRight[0]*bias;
        force[1]+=myRight[1]*bias;
      }
    }
  }
  return force;
}

function routeGoal(actor,plan) {
  const points=plan.points;
  const reverse=!!actor.social.reversed;
  let goal=actor.social.goal;
  if(distance(position(actor),points[goal])<.48) {
    goal=reverse?(goal-1+points.length)%points.length:(goal+1)%points.length;
  }
  return {goal,target:points[goal]};
}

function canOccupy(layout,x,z,r,actor,signal,time) {
  const b=layout.bounds;
  if(x-r<b.x1||x+r>b.x2||z-r<b.z1||z+r>b.z2)return false;
  if(layout.traversable?.(x,z,r)===false)return false;
  if(staticNear(layout,x,z,r).some(o=>o.solid!==false&&intersects(o,x,z,r)))return false;
  const road=layout.roadAt?layout.roadAt(x,z):layout.roads?.find(o=>contains(o,x,z));
  if(!road)return true;
  const c=layout.crossings.find(o=>contains(o,x,z));
  if(!c)return false;
  const state=signal?.(time,c)?.state;
  // Pedestrians already crossing may clear it after their light changes.
  return state!=='stop'||contains(c,actor.x,actor.z);
}

function physicalClear(actor,x,z,others,robot,robotRadius) {
  for(const other of others) {
    if(other.id===actor.id||other.kind==='robot')continue;
    if(other.kind==='pedestrian') {
      if(Math.hypot(other.x-x,other.z-z)<bodyRadius*2+.015)return false;
    } else if(intersects(trafficBox(other,true),x,z,bodyRadius+.025))return false;
  }
  return Math.hypot(robot.x-x,robot.z-z)>=bodyRadius+robotRadius+.025;
}

function predictCost(actor,v,others,robot) {
  const s=actor.social,preferred=[s.preferredVx,s.preferredVz];
  let cost=(v[0]-preferred[0])**2+(v[1]-preferred[1])**2;
  cost+=.08*((v[0]-s.vx)**2+(v[1]-s.vz)**2);
  for(const other of others) {
    if(other.id===actor.id)continue;
    const rel=[other.x-actor.x,other.z-actor.z],ov=velocity(other);
    const dv=[v[0]-ov[0],v[1]-ov[1]],vv=dot(dv,dv);
    const t=vv>1e-7?clamp(dot(rel,dv)/vv,0,2.5):0;
    const d=Math.hypot(rel[0]-dv[0]*t,rel[1]-dv[1]*t);
    const radius=other.kind==='robot'?bodyRadius+(other.radius??.3):other.kind==='pedestrian'?bodyRadius*2:1.65;
    const comfort=radius+(s.groupId>=0&&s.groupId===other.social?.groupId? .12:.35);
    if(d<comfort)cost+=(comfort-d)**2*12/(.3+t);
    if(d<radius&&t>0)cost+=35*(radius-d+.05)/(t+.12);
  }
  return cost;
}

function chooseVelocity(actor,desired,others,robot,layout,signal,time,dt) {
  const [ux,uz]=unit(desired),speed=length(desired),s=actor.social;
  // In the same 2.3 m interaction zone as the single-walker bypass, two
  // walkers can pin each other beside a stopped robot. Leave distant pairs
  // and scripted waits alone.
  const stalledPair=s.blockedSeconds>.5 && speed>0 && Math.abs(robot.speed)<.16 &&
    Math.hypot(robot.x-actor.x,robot.z-actor.z)<2.3 && others.some(o=>
      o.kind==='pedestrian' && o.social?.blockedSeconds>.5 && !o.social.stationary &&
      o.social.pauseUntil<=time && Math.hypot(o.x-actor.x,o.z-actor.z)<2*bodyRadius+.07);
  // Keep checking during the first strides apart, or the next step can
  // immediately re-enter the blocked configuration.
  if(stalledPair)s.separateUntil=time+1.2;
  const constrained=s.passingSide || time<(s.separateUntil??0);
  // Distracted walkers can have an empty neighbour list while passing the
  // robot. The fast path must respect its footprint just like the sampler.
  const valid=(x,z)=>canOccupy(layout,x,z,bodyRadius,actor,signal,time) &&
    (!constrained || physicalClear(actor,x,z,others,robot,robot.radius));
  if(!others.length) {
    const change=Math.hypot(desired[0]-s.vx,desired[1]-s.vz),factor=change?Math.min(1,2.4*dt/change):1;
    const v=[s.vx+(desired[0]-s.vx)*factor,s.vz+(desired[1]-s.vz)*factor];
    if(valid(actor.x+v[0]*dt,actor.z+v[1]*dt))return v;
  }
  const candidates=[[0,0],desired];
  for(const scale of [1,.65,.3])for(const angle of [0,.36,-.36,.75,-.75,1.25,-1.25]) {
    const a=angle+s.sideBias*.035,c=Math.cos(a),q=Math.sin(a);
    candidates.push([(ux*c-uz*q)*speed*scale,(ux*q+uz*c)*speed*scale]);
  }
  if(constrained) candidates.push([-uz*speed,ux*speed],[uz*speed,-ux*speed],[-ux*speed,-uz*speed]);
  let best=[0,0],score=Infinity;
  for(let v of candidates) {
    const acceleration=Math.hypot(v[0]-s.vx,v[1]-s.vz),maxChange=2.4*dt;
    if(acceleration>maxChange&&length(v)>0)v=[s.vx+(v[0]-s.vx)*maxChange/acceleration,s.vz+(v[1]-s.vz)*maxChange/acceleration];
    const x=actor.x+v[0]*dt,z=actor.z+v[1]*dt;
    if(!valid(x,z))continue;
    const cost=predictCost(actor,v,others,robot);
    if(cost<score){score=cost;best=v;}
  }
  return best;
}

function initialize(actors,plans,layout,seed,domain={}) {
  const random=randomSource(seed^0x79bf14);
  const placed=[];
  return actors.map(actor=>{
    const plan=plans.get(actor.id);
    if(actor.kind!=='pedestrian'||!plan)return actor;
    let x=actor.x,z=actor.z;
    const occupied=(px,pz)=>layout.colliders.some(o=>o.solid!==false&&intersects(o,px,pz,bodyRadius))||
      placed.some(o=>Math.hypot(px-o.x,pz-o.z)<bodyRadius*2+.05)||
      actors.some(o=>o.kind!=='pedestrian'&&intersects(trafficBox(o,true),px,pz,bodyRadius+.04))||
      (domain.initialRobot&&Math.hypot(px-domain.initialRobot.x,pz-domain.initialRobot.z)<bodyRadius+(domain.robotRadius??.46)+.15)||
      layout.traversable?.(px,pz,bodyRadius)===false;
    if(occupied(x,z)) {
      let found=false;
      for(let ring=1;ring<=6&&!found;ring++)for(let i=0;i<16;i++) {
        const a=i*Math.PI/8,px=actor.x+Math.cos(a)*ring*.28,pz=actor.z+Math.sin(a)*ring*.28;
        if(!occupied(px,pz)){x=px;z=pz;found=true;break;}
      }
      if(!found)outer:for(let i=1;i<plan.points.length;i++)for(let t=0;t<=1;t+=.1) {
        const a=plan.points[i-1],b=plan.points[i],px=a[0]+(b[0]-a[0])*t,pz=a[1]+(b[1]-a[1])*t;
        if(!occupied(px,pz)){x=px;z=pz;found=true;break outer;}
      }
      if(!found)throw new RangeError('No valid pedestrian spawn for '+actor.id);
    }
    placed.push({x,z});
    const facing=forward(actor.yaw);
    let goal=0,score=Infinity;
    for(let i=0;i<plan.points.length;i++) {
      const p=plan.points[i],d=distance([x,z],p);
      const value=d+(dot(unit([p[0]-x,p[1]-z]),facing)<0?1000:0);
      if(d>.35&&value<score){goal=i;score=value;}
    }
    const temperament=plan.temperament??temperaments[Math.floor(random()*temperaments.length)];
    const speed=plan.stationary?0:(plan.speed??1.1);
    const yaw=plan.facePoint?heading([x,z],plan.facePoint):actor.yaw;
    return {...actor,x,z,y:layout.surfaceAt(x,z),yaw,speed:0,progress:0,social:{
      goal,preferredSpeed:speed,temperament,groupId:plan.groupId??-1,
      keepRight:!!plan.keepRight,stationary:!!plan.stationary,facePoint:plan.facePoint??null,
      reversed:false,uturned:false,
      vx:0,vz:0,preferredVx:0,preferredVz:0,sideBias:plan.keepRight?1:(random()<.5?-1:1),
      nextSenseAt:0,reactionSeconds:.16+random()*.32,memory:null,pauseUntil:0,
      traveled:0,blockedSeconds:0,
    }};
  });
}

export function socialTraffic(base,layout,seed,signal,plans) {
  if(!plans?.size)return base;
  return {...base,socialVersion,
    createTraffic:(...args)=>initialize(base.createTraffic(...args),plans,layout,seed,args[1]),
    advanceTraffic(actors,player,time,dt,domain) {
      // The scripted driver still owns cars/bikes. Pedestrian route progress is
      // private to the interactive driver and never advances on a wall clock.
      const scripted=base.advanceTraffic(actors.map(a=>a.social?{...a,progress:a.social.scriptedProgress??0}:a),
        player,time,dt,{...domain,socialNavigation:true});
      const grid=new Neighborhood(actors),groups=new Map();
      for(const a of actors)if(a.social?.groupId>=0) {
        if(!groups.has(a.social.groupId))groups.set(a.social.groupId,[]);
        groups.get(a.social.groupId).push(a);
      }
      const robot={...player,id:'__robot',kind:'robot',radius:domain.robotRadius??.32};
      const proposed=actors.map((actor,index)=>{
        if(!actor.social)return scripted[index];
        const s={...actor.social},plan=plans.get(actor.id),{goal,target:initialTarget}=routeGoal(actor,plan);
        s.goal=goal;s.scriptedProgress=scripted[index].progress;
        if(plan.pauseAt&&!s.pausedAtWaypoint&&distance(position(actor),plan.pauseAt)<.5&&
           distance(position(actor),position(robot))<8) {
          s.pauseUntil=time+2.4;s.pausedAtWaypoint=true;
        }
        let target=initialTarget;
        if(plan.uturnAt&&!s.uturned&&distance(position(actor),plan.uturnAt)<.55&&
           distance(position(actor),position(robot))<9.5) {
          s.pauseUntil=time+.85;s.uturned=true;s.reversed=!s.reversed;
          const prevIdx=distance(position(actor),plan.points[goal])<.65
            ?(goal-1+plan.points.length)%plan.points.length
            :(goal-2+plan.points.length)%plan.points.length;
          s.goal=prevIdx;
          target=plan.points[s.goal];
        }
        if(s.stationary) {
          const facingYaw=s.facePoint?heading(position(actor),s.facePoint):actor.yaw;
          return {...actor,yaw:facingYaw,social:s};
        }
        const nearby=grid.near(actor.x,actor.z,5.5).filter(a=>a.id!==actor.id);
        if(time>=s.nextSenseAt) {
          s.nextSenseAt=time+s.reactionSeconds;
          s.memory=s.temperament!=='distracted'&&visible(actor,robot,staticNear(layout,actor.x,actor.z,7.5))
            ?{...robot,seenAt:time}:null;
          if(s.memory&&s.temperament==='curious'&&!s.noticed&&distance(position(actor),position(robot))<3) {
            s.pauseUntil=time+.6;s.noticed=true;
          }
        }
        const perceived=s.memory&&time-s.memory.seenAt<.8?s.memory:null;
        const others=perceived?[...nearby,perceived]:nearby;
        // A shuttle endpoint can be occupied by a stopped robot. Turn back
        // on the approach side instead of continually orbiting that endpoint.
        const blocked=s.blockedSeconds>.35 && Math.abs(robot.speed)<.16;
        if(blocked && s.pauseUntil<=time &&
           distance(position(actor),position(robot))<robot.radius+bodyRadius+.55 &&
           distance(target,position(robot))<robot.radius+bodyRadius+.025 &&
           visible(actor,robot,staticNear(layout,actor.x,actor.z,3))) {
          const next=(s.goal+(s.reversed?-1:1)+plan.points.length)%plan.points.length;
          const exit=plan.points[next];
          const approach=unit([target[0]-actor.x,target[1]-actor.z]);
          const outward=unit([exit[0]-actor.x,exit[1]-actor.z]);
          if(dot(approach,outward)<-.5 && distance(exit,position(robot))>robot.radius+bodyRadius+.48) {
            s.goal=next;
            target=exit;
            s.passingSide=null;
          }
        }
        let dir=unit([target[0]-actor.x,target[1]-actor.z]);
        const toRobot=[robot.x-actor.x,robot.z-actor.z];
        const along=dot(dir,toRobot),side=dir[0]*toRobot[1]-dir[1]*toRobot[0];
        if (Math.abs(robot.speed)<.16 && along>-.45 && along<2.3 && Math.abs(side)<1.05 &&
            (s.passingSide || s.blockedSeconds>.35 && visible(actor,robot,staticNear(layout,actor.x,actor.z,3)))) {
          const right=[-dir[1],dir[0]];
          const first=s.passingSide??(Math.abs(side)>.12?-Math.sign(side):s.sideBias);
          const goalFor=sign=>[
            robot.x+dir[0]*.45+right[0]*sign*(robot.radius+bodyRadius+.42),
            robot.z+dir[1]*.45+right[1]*sign*(robot.radius+bodyRadius+.42),
          ];
          const open=[first,-first].find(sign=>canOccupy(layout,...goalFor(sign),bodyRadius,actor,signal,time));
          if (open) {
            const waypoint=goalFor(open);
            dir=unit([waypoint[0]-actor.x,waypoint[1]-actor.z]);
            s.passingSide=open;
          }
        } else {
          s.passingSide=null;
        }
        const preferredSpeed=s.preferredSpeed*(1-domain.wet*.12)*(s.pauseUntil>time?0:1);
        const force=socialForce({...actor,social:s},others);
        for(const obstacle of staticNear(layout,actor.x,actor.z,1.1)) {
          if(obstacle.solid===false)continue;
          const d=areaDistance(obstacle,actor.x,actor.z);
          if(d>1.1)continue;
          const closest=nearestBoundary(obstacle,actor.x,actor.z),away=unit([actor.x-closest[0],actor.z-closest[1]]);
          const strength=2.8*Math.exp(-(d-bodyRadius)/.22);
          force[0]+=away[0]*strength;force[1]+=away[1]*strength;
        }
        let desired=dir.map((n,i)=>n*preferredSpeed+force[i]*.19);
        const members=groups.get(s.groupId);
        if(members?.length>1) {
          const center=members.reduce((c,a)=>[c[0]+a.x/members.length,c[1]+a.z/members.length],[0,0]);
          const separation=distance(center,position(actor));
          if(separation>.65)desired=desired.map((v,i)=>v+(center[i]-position(actor)[i])*.30);
        }
        const speed=length(desired);
        if(speed>preferredSpeed&&speed>0)desired=desired.map(v=>v*preferredSpeed/speed);
        s.preferredVx=dir[0]*preferredSpeed;s.preferredVz=dir[1]*preferredSpeed;
        const temporary={...actor,social:s};
        const v=chooseVelocity(temporary,desired,others,robot,layout,signal,time,dt);
        const x=actor.x+v[0]*dt,z=actor.z+v[1]*dt;
        return {...temporary,x,z,y:layout.surfaceAt(x,z)};
      });
      // Resolve physical footprints against the same pre-step world, then
      // arbitrate simultaneous pedestrian contacts. No force can tunnel through
      // the robot or static geometry, including distracted pedestrians.
      for(let i=0;i<proposed.length;i++) {
        const a=proposed[i],old=actors[i];if(!a.social)continue;
        const near=grid.near(a.x,a.z,3.5);
        if(!physicalClear(a,a.x,a.z,near,robot,robot.radius)) {
          a.x=old.x;a.z=old.z;a.y=old.y;
        }
      }
      for(let i=0;i<proposed.length;i++)for(let j=i+1;j<proposed.length;j++) {
        const a=proposed[i],b=proposed[j];
        if(!a.social||!b.social||Math.hypot(a.x-b.x,a.z-b.z)>=bodyRadius*2+.01)continue;
        a.x=actors[i].x;a.z=actors[i].z;a.y=actors[i].y;
        b.x=actors[j].x;b.z=actors[j].z;b.y=actors[j].y;
      }
      return proposed.map((a,i)=>{
        if(!a.social)return a;
        const old=actors[i],dx=a.x-old.x,dz=a.z-old.z,speed=Math.hypot(dx,dz)/dt;
        a.speed=speed;a.social.vx=dx/dt;a.social.vz=dz/dt;
        if(speed>.015)a.yaw=heading(position(old),position(a));
        a.progress=old.progress+speed*dt;
        a.social.traveled=a.progress;
        a.social.blockedSeconds=speed<.08?old.social.blockedSeconds+dt:0;
        return a;
      });
    },
  };
}

export {bodyRadius as pedestrianRadius};
