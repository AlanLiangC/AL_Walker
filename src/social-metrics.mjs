import { clamp, forward } from './math.mjs';

// Evaluation only. These aggregates are intentionally absent from observePolicy.
export class SocialMetrics {
  constructor(robotRadius) {
    this.radius=robotRadius;this.elapsed=0;this.minimumClearance=null;this.minimumTtc=null;
    this.personalSpacePersonSeconds=0;this.groupSpaceSeconds=0;this.groupIntrusions=0;
    this.nearMisses=0;this.stoppedSeconds=0;this.nearbyHumanSlowdownPersonSeconds=0;
    this.accelerationIntegral=0;this.jerkIntegral=0;this.previousAcceleration=0;
    this.encounterIds=new Set();this.nearMissIds=new Set();this.activeGroups=new Set();
    this.insidePersonalSpace=false;
    this.contactIds=new Set();this.pedestrianContacts=0;
  }
  update(previous,player,actors,dt,contacts) {
    this.elapsed+=dt;
    const velocity=[(player.x-previous.x)/dt,(player.z-previous.z)/dt];
    const acceleration=(player.speed-previous.speed)/dt;
    this.accelerationIntegral+=Math.abs(acceleration)*dt;
    this.jerkIntegral+=Math.abs(acceleration-this.previousAcceleration);
    this.previousAcceleration=acceleration;
    if(Math.abs(player.speed)<.08)this.stoppedSeconds+=dt;
    this.insidePersonalSpace=false;
    const groups=new Map(),newNearMiss=new Set(),newContacts=new Set();
    for(const a of actors) {
      if(a.kind!=='pedestrian')continue;
      const dx=player.x-a.x,dz=player.z-a.z,d=Math.hypot(dx,dz),clearance=d-this.radius-.29;
      this.minimumClearance=this.minimumClearance===null?clearance:Math.min(this.minimumClearance,clearance);
      if(d<4)this.encounterIds.add(a.id);
      const f=forward(a.yaw),ahead=dx*f[0]+dz*f[1],side=dx*f[1]-dz*f[0];
      const longitudinal=this.radius+.29+(ahead>=0?.9:.35),lateral=this.radius+.29+.35;
      if((ahead/longitudinal)**2+(side/lateral)**2<1) {
        this.personalSpacePersonSeconds+=dt;
        this.insidePersonalSpace=true;
      }
      if(d<2.5&&a.social)this.nearbyHumanSlowdownPersonSeconds+=dt*clamp(
        1-a.speed/Math.max(.1,a.social.preferredSpeed),0,1);
      const av=a.social?[a.social.vx,a.social.vz]:f.map(n=>n*a.speed);
      const rx=a.x-player.x,rz=a.z-player.z,vx=av[0]-velocity[0],vz=av[1]-velocity[1];
      const vv=vx*vx+vz*vz,rv=rx*vx+rz*vz,r=this.radius+.29;
      const disc=rv*rv-vv*(rx*rx+rz*rz-r*r);
      if(vv>1e-8&&rv<0&&disc>=0) {
        const t=(-rv-Math.sqrt(disc))/vv;
        if(t>=0){this.minimumTtc=this.minimumTtc===null?t:Math.min(this.minimumTtc,t);
          if(t<1.5){newNearMiss.add(a.id);if(!this.nearMissIds.has(a.id))this.nearMisses++;}}
      }
      if(contacts.has(a.id)){newContacts.add(a.id);if(!this.contactIds.has(a.id))this.pedestrianContacts++;}
      if(a.social?.groupId>=0){
        if(!groups.has(a.social.groupId))groups.set(a.social.groupId,[]);
        groups.get(a.social.groupId).push(a);
      }
    }
    const activeGroups=new Set();
    for(const [id,members] of groups)for(let i=0;i<members.length;i++)for(let j=i+1;j<members.length;j++) {
      const a=members[i],b=members[j],dx=b.x-a.x,dz=b.z-a.z,dd=dx*dx+dz*dz;
      if(dd<.25||dd>12.25)continue;
      const t=((player.x-a.x)*dx+(player.z-a.z)*dz)/dd;
      if(t>.12&&t<.88&&Math.hypot(player.x-a.x-dx*t,player.z-a.z-dz*t)<this.radius+.36)activeGroups.add(id);
    }
    if(activeGroups.size)this.groupSpaceSeconds+=dt;
    for(const id of activeGroups)if(!this.activeGroups.has(id))this.groupIntrusions++;
    this.activeGroups=activeGroups;this.nearMissIds=newNearMiss;this.contactIds=newContacts;
  }
  snapshot() {
    const rounded=x=>x===null?null:Number(x.toFixed(5));
    return {
      elapsed:rounded(this.elapsed),encounteredPeople:this.encounterIds.size,
      minimumSurfaceClearance:rounded(this.minimumClearance),minimumTtc:rounded(this.minimumTtc),
      personalSpacePersonSeconds:rounded(this.personalSpacePersonSeconds),
      groupSpaceSeconds:rounded(this.groupSpaceSeconds),groupIntrusions:this.groupIntrusions,
      nearMisses:this.nearMisses,pedestrianContacts:this.pedestrianContacts,
      stoppedSeconds:rounded(this.stoppedSeconds),
      nearbyHumanSlowdownPersonSeconds:rounded(this.nearbyHumanSlowdownPersonSeconds),
      meanAbsoluteAcceleration:rounded(this.elapsed?this.accelerationIntegral/this.elapsed:0),
      meanAbsoluteJerk:rounded(this.elapsed?this.jerkIntegral/this.elapsed:0),
    };
  }
}
