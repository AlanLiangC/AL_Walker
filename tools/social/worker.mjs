// One isolated, synchronous simulation per stdin/stdout channel. Rendering is
// requested separately with the immutable visual state, using the same tick.
import {createInterface} from 'node:readline';
import {CityEngine,STEP_SECONDS} from '../../src/engine.mjs';
import {visualState} from '../../src/visual-state.mjs';
import {sensorPose} from '../../src/sensors.mjs';
import {rigMotion} from '../../src/domain.mjs';

let engine,done=false,terminateOnCritical=true,nativeSensors=false;
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})) {
  let request;
  try {
    request=JSON.parse(line);
    if(request.command==='close')break;
    let reward=0;
    if(request.command==='reset') {
      engine=new CityEngine({...request.config,recordTrajectory:true});done=false;
      nativeSensors=!!request.config?.synchronousNative;
      terminateOnCritical=request.config?.terminateOnCritical??true;
      if(request.config?.synchronousNative)engine.sensors=engine.sensors.map(s=>
        ['rgb','depth','lidar'].includes(s.type)?{...s,rateHz:20,latencyMs:0}:s);
    }
    else if(request.command==='step') {
      if(!engine)throw Error('reset required');
      if(done)throw Error('episode finished; reset required');
      const old=engine.snapshot(),oldRemaining=old.navigation.remaining;
      engine.step(request.action,request.ticks??1);
      const next=engine.snapshot();
      reward=(oldRemaining-next.navigation.remaining)*.15-(next.time-old.time)*.015
        -(next.social.personalSpacePersonSeconds-old.social.personalSpacePersonSeconds)*.4
        -(next.social.groupIntrusions-old.social.groupIntrusions)*2
        -(old.score-next.score)*.15
        -next.events.slice(old.events.length).filter(e=>e.critical).length*25
        +(next.status==='success'?10:0);
    } else if(request.command!=='observe')throw Error('unknown command');
    const snapshot=engine.snapshot(),rgb=engine.sensors.find(s=>s.type==='rgb');
    const rig=rigMotion(engine.player,engine.time,engine.domain,engine.world.surfaceAt,engine.world.bounds);
    const pose=sensorPose(engine.player,rgb??{forward:0,right:0,height:.66,yaw:0,pitch:0},rig);
    const eye=[pose.x,pose.y,pose.z],f=[Math.sin(pose.yaw),-Math.cos(pose.yaw)];
    const camera={eye,target:[pose.x+f[0]*4,pose.y+Math.tan(pose.pitch)*4,pose.z+f[1]*4],fov:rgb?.fov??86,far:160};
    const critical=terminateOnCritical&&snapshot.events.some(e=>e.critical);
    done=snapshot.status!=='running'||critical;
    const sensorConfig=nativeSensors?engine.sensors.filter(s=>!['rgb','depth','lidar'].includes(s.type)):engine.sensors;
    const result={id:request.id,observation:engine.observePolicy(undefined,sensorConfig),reward,
      terminated:critical||snapshot.status!=='running'&&snapshot.reason!=='timeout',truncated:snapshot.reason==='timeout',
      info:{simTick:engine.ticks,stepSeconds:STEP_SECONDS,status:snapshot.status,reason:snapshot.reason,
        score:snapshot.score,events:snapshot.events,social:snapshot.social,behaviorVersion:snapshot.behaviorVersion,
        ...(snapshot.checkpointProgress?{checkpointProgress:snapshot.checkpointProgress}:{}),
        ...(critical?{trainingTermination:'critical-rule'}:{})},
      visual:visualState(engine,camera)};
    process.stdout.write(JSON.stringify(result)+'\n');
  }catch(error){process.stdout.write(JSON.stringify({id:request?.id,error:error.message})+'\n');}
}
