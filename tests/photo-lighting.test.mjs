import assert from 'node:assert/strict';
import test from 'node:test';
import { renderPhoto } from '../src/photo-view.mjs';

const config={endpoint:'http://localhost/eden'};

function mockRenderer(t,{lighting='cinematic',skipSensors=false,lidarFrame=23}={}) {
  let request;
  t.mock.method(globalThis,'fetch',async (url,options)=>{
    if (options.method==='POST') {
      request=JSON.parse(options.body);
      const headers={
        'X-CityNav-Frame':request.key,
        'X-CityNav-Method':request.method,
        'X-CityNav-Tick':String(request.tick),
        'X-CityNav-Presentation':lighting,
      };
      if(request.nativeSensors&&!skipSensors)headers['X-CityNav-Native-Sensors']='1';
      return new Response('rgb',{headers});
    }
    assert.equal(url,config.endpoint+'/photo/sensors/'+request.key);
    const packet={sampleTick:request.tick,depthMeters:[3.25]};
    if(request.method==='city-native'){
      packet.frame=23;
      packet.lidar={sampleTick:request.tick,frame:lidarFrame};
    }
    return Response.json(packet);
  });
  return ()=>request;
}

test('both UE backends return synchronous depth with cinematic RGB',async t=>{
  const last=mockRenderer(t);
  for(const method of ['city-ue','city-native']){
    const frame=await renderPhoto(config,{method,tick:6,imageFormat:'png',presentation:'cinematic'});
    assert.equal(last().nativeSensors,true);
    assert.equal(frame.presentation,'cinematic');
    assert.equal(frame.nativeSensors.sampleTick,6);
    assert.equal(frame.nativeSensors.depthMeters[0],3.25);
  }
});

test('live JPEG follows the service default without requesting a sensor payload',async t=>{
  const last=mockRenderer(t);
  const frame=await renderPhoto(config,{method:'city-native',tick:7,imageFormat:'jpeg'});
  assert.equal(last().nativeSensors,undefined);
  assert.equal(frame.nativeSensors,undefined);
  assert.equal(frame.presentation,'cinematic');
  await assert.rejects(renderPhoto(config,{method:'city-native',tick:7,presentation:'standard'}),/不匹配/);
});

test('an absent depth packet fails the observation',async t=>{
  mockRenderer(t,{skipSensors:true});
  await assert.rejects(renderPhoto(config,{method:'city-ue',tick:8}),/同步传感器/);
});

test('a lidar scan from another CARLA frame fails the observation',async t=>{
  mockRenderer(t,{lidarFrame:22});
  await assert.rejects(renderPhoto(config,{method:'city-native',tick:9}),/时间戳/);
});
