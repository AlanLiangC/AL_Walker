async function jsonConfig(config,path) {
  const headers=config.token?{Authorization:'Bearer '+config.token}:{};
  const response=await fetch(config.endpoint+path,{headers,cache:'no-store',signal:AbortSignal.timeout(4000)});
  if (!response.ok) throw Error('HTTP '+response.status);
  return response.json();
}

export async function photoProfile(config) {
  if ((await jsonConfig(config,'/config')).photo) return jsonConfig(config,'/photo/config');
}

export function photoSupports(method,context) {
  const scene=context.sceneId??context.scene;
  return !!method?.available&&(method.scenes?
    method.scenes.includes(scene)&&method.domains.includes(context.domain):
    method.scene===scene&&method.weather===context.weather&&
      (method.episode===undefined||method.episode===context.episodeId&&method.seed===context.seed));
}

export async function renderPhoto(config,state,signal) {
  const key=crypto.randomUUID();
  const captureSensors=state.nativeSensors??(['city-native','city-ue'].includes(state.method)&&state.imageFormat!=='jpeg');
  const headers={'Content-Type':'application/json'};
  if (config.token) headers.Authorization='Bearer '+config.token;
  const res=await fetch(config.endpoint+'/photo/frame',{
    method:'POST',headers,body:JSON.stringify({...state,key,
      ...(captureSensors?{nativeSensors:true}:{})}),signal,cache:'no-store',
  });
  if (!res.ok) throw Error('HTTP '+res.status);
  const method=res.headers.get('X-CityNav-Method');
  const presentation=res.headers.get('X-CityNav-Presentation');
  if (res.headers.get('X-CityNav-Frame')!==key||res.headers.get('X-CityNav-Tick')!==String(state.tick)||
      method!==state.method||(state.presentation!==undefined&&presentation!==state.presentation)) {
    throw Error('渲染帧与仿真状态不匹配');
  }
  const timings=Object.fromEntries([...(res.headers.get('Server-Timing')??'').matchAll(/(\w+);dur=([\d.]+)/g)]
    .map(([,name,value])=>[name,Number(value)]));
  const image=await res.blob();let nativeSensors;
  if(res.headers.get('X-CityNav-Native-Sensors')==='1') {
    const sensorResponse=await fetch(config.endpoint+'/photo/sensors/'+key,{headers,signal,cache:'no-store'});
    if(!sensorResponse.ok)throw Error('原生传感器观测不可用');
    nativeSensors=await sensorResponse.json();
    if(nativeSensors.sampleTick!==state.tick||nativeSensors.lidar&&
        (nativeSensors.lidar.sampleTick!==state.tick||nativeSensors.lidar.frame!==nativeSensors.frame)) {
      throw Error('原生传感器时间戳不匹配');
    }
  }
  if(captureSensors&&!nativeSensors)throw Error('渲染器未返回同步传感器数据');
  return { key,tick:state.tick,method,renderMs:Number(res.headers.get('X-CityNav-Render-Ms')),
    timings,image,...(presentation?{presentation}:{}),...(nativeSensors?{nativeSensors}:{}) };
}

function transportTime(frame) {
  if (!frame) return 0;
  return Math.max(0,(frame.requestMs??0)-(frame.renderMs??0)-(frame.timings?.queue??0));
}

export class PhotoView {
  constructor(changed,paint) {
    this.changed=changed;
    this.paint=paint;
    this.revision=0;
    this.phase='off';
    this.frame=null;
    this.requests=new Set();
    this.lastPresentedAt=-Infinity;
    this.queue=[];
  }

  invalidate() {
    this.revision++;
    this.frame=null;
    this.phase='off';
    for (const entry of this.queue) entry.image.close();
    this.queue=[];
    this.nextPresent=null;
    this.nextCapture=null;
  }

  ready(tick) {
    return this.frame?.tick===tick;
  }

  get bufferDepth() {
    const roundTrip=Math.max(transportTime(this.frame),transportTime(this.queue.at(-1)?.frame));
    return roundTrip>100?3:2;
  }

  capture(engine,request,{realtime=false,now=0}={}) {
    // The capture engines are serial. Base the number of in-flight requests on
    // transport time so a slow frame does not cause a growing renderer backlog.
    const roundTrip=Math.max(transportTime(this.frame),transportTime(this.queue.at(-1)?.frame));
    const capacity=!this.frame?1:Math.max(3,Math.min(8,Math.ceil(roundTrip/(1000/30))+2));
    if ((!realtime&&this.pending)||realtime&&this.requests.size>=capacity||
        (!realtime&&this.ready(engine.ticks))||this.phase==='error'||realtime&&now+1<(this.nextCapture??0)||
        realtime&&this.queue.length>=this.bufferDepth+1) return;
    if (realtime) {
      // Refill after network jitter; once buffered, backpressure limits capture
      // to presentation cadence instead of permanently losing the jitter buffer.
      const period=1000/(this.queue.length<this.bufferDepth?40:30);
      this.nextCapture=Math.max((this.nextCapture??now)+period,now);
    }
    const operation=this.paintNext(engine,request,realtime);
    this.requests.add(operation);
    this.pending=Promise.allSettled([...this.requests]);
    operation.finally(()=>{
      this.requests.delete(operation);
      this.pending=this.requests.size?Promise.allSettled([...this.requests]):null;
      this.changed();
    });
  }

  async paintNext(engine,request,realtime=false) {
    const revision=this.revision;
    this.phase='waiting';
    this.changed();
    try {
      const frame=await request();
      const image=await createImageBitmap(frame.image);
      let retained=false;
      try {
        if (this.revision!==revision||(!realtime&&frame.tick!==engine.ticks)||
            realtime&&(frame.tick>engine.ticks||engine.ticks-frame.tick>10||frame.capturedAt<this.lastPresentedAt)) return;
        if (realtime) {
          this.queue.push({image,frame});
          this.queue.sort((a,b)=>a.frame.capturedAt-b.frame.capturedAt);
          while (this.queue.length>this.bufferDepth+2) this.queue.shift().image.close();
          retained=true;
          return;
        }
        this.paint(image,frame);
        this.frame=frame;
        this.phase='ready';
      } finally {
        if (!retained) image.close();
      }
    } catch {
      if (this.revision===revision) this.phase='error';
    }
  }

  present(engine,now) {
    if (!this.queue.length) return;
    if (this.nextPresent==null) {
      if (this.queue.length<this.bufferDepth) return;
      this.nextPresent=now;
    }
    if (now+1<this.nextPresent) return;
    this.nextPresent=Math.max(this.nextPresent+1000/30,now-1000/30);
    while (this.queue.length) {
      const {image,frame}=this.queue.shift();
      try {
        if (frame.capturedAt<this.lastPresentedAt||frame.tick>engine.ticks||engine.ticks-frame.tick>10) continue;
        this.paint(image,frame);
        this.lastPresentedAt=frame.capturedAt;
        this.frame={...frame,presentedAt:now};
        this.phase='ready';
        this.changed();
        return;
      } finally { image.close(); }
    }
  }
}
