import { crossingSignal } from './city.mjs';

// CityEngine owns all transforms and simulation time sent to a renderer.
export function visualScene(world) {
  return world.episode?.sceneId??(world.id==='city'?'classic-city':undefined);
}

export function visualWeather(domain) {
  return domain.weather?.snow?'snow':domain.night?'night':domain.weather?.rain?'rain':
    domain.weather?'fog':domain.wet?'wet':'day';
}

export function visualState(engine,camera) {
  const {world}=engine;
  return {
    scene:visualScene(world),
    episodeId:world.episode?.id??engine.task.id,
    robotId:engine.robotId,
    seed:engine.seed,
    domain:engine.domain.id,
    weather:visualWeather(engine.domain),
    tick:engine.ticks,
    ...(engine.presentationTime===undefined?{}:{renderTime:engine.presentationTime}),
    camera,
    actors:engine.actors.map(({id,kind,color,x,y,z,yaw,speed,progress})=>({
      id,mesh:kind+':'+color,x,y,z,yaw,
      ...(kind==='pedestrian'?{stride:speed?Math.round(Math.sin(engine.time*9+progress)*2):0,
        walkPhase:speed>0&&progress>0?(progress%1.25)/1.25:null,
        walkPose:speed>0&&progress>0?1+Math.floor(progress/1.25*8)%8:0}:{}),
    })),
    signals:Object.fromEntries(world.crossings.filter(c=>c.road!=='local'&&!['stop','yield'].includes(c.mode))
      .map(c=>[c.id,(world.crossingSignal??crossingSignal)(engine.time,c).state==='walk'])),
  };
}
