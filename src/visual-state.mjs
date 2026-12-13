import { sensorPose } from './sensors.mjs';
import { rigMotion } from './domain.mjs';

// CityEngine owns all transforms and simulation time sent to a renderer.
export function visualScene(world) {
  return world.episode.sceneId;
}

export function visualWeather(domain) {
  return domain.weather?.snow?'snow':domain.night?'night':domain.weather?.rain?'rain':
    domain.weather?'fog':domain.wet?'wet':'day';
}

export function visualState(engine,camera) {
  const {world}=engine;
  const rig=rigMotion(engine.player,engine.time,engine.domain,world.surfaceAt,world.bounds);
  return {
    scene:visualScene(world),
    episodeId:world.episode.id,
    robotId:engine.robotId,
    seed:engine.seed,
    domain:engine.domain.id,
    weather:visualWeather(engine.domain),
    ...(world.episode.domain===engine.domain.id && world.episode.look ? {episodeLook:world.episode.look} : {}),
    tick:engine.ticks,
    ...(engine.presentationTime===undefined?{}:{renderTime:engine.presentationTime}),
    camera,
    ...(world.layout?.native?{nativeMap:world.layout.native.nativeMap,nativeRig:engine.sensors.filter(s=>['depth','lidar'].includes(s.type)).map(s=>{
      const pose=sensorPose(engine.player,s,rig),f=[Math.sin(pose.yaw),-Math.cos(pose.yaw)];
      return {id:s.id,type:s.type,fov:s.fov,range:s.range,rays:s.rays,
        camera:{eye:[pose.x,pose.y,pose.z],target:[pose.x+f[0]*4,pose.y+Math.tan(pose.pitch)*4,pose.z+f[1]*4],fov:s.fov}};
    })}:{}),
    actors:engine.actors.map(({id,kind,color,x,y,z,yaw,speed,progress,nativeBlueprint})=>({
      id,mesh:kind+':'+color,x,y,z,yaw,
      ...(nativeBlueprint?{nativeBlueprint}:{}),
      // Two wheel revolutions per pedal stroke. Stopped cyclists hold the last pose.
      ...(kind==='bike'&&!world.layout?.native&&Number.isFinite(progress)?
        {cyclePhase:((progress/(4*Math.PI*.338))%1+1)%1}:{}),
      ...(kind==='pedestrian'?{stride:speed?Math.round(Math.sin(engine.time*9+progress)*2):0,
        walkPhase:speed>0&&progress>0?(progress%1.25)/1.25:null,
        walkPose:speed>0&&progress>0?1+Math.floor(progress/1.25*8)%8:0}:{}),
    })),
    signals:Object.fromEntries(world.crossings.filter(c=>c.road!=='local'&&!['stop','yield'].includes(c.mode))
      .map(c=>[c.id,world.crossingSignal(engine.time,c).state==='walk'])),
  };
}
