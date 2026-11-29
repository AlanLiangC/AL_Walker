import { STEP_SECONDS } from './engine.mjs';

export class RealtimeNavigation {
  constructor(engine,{capture,observe,onAdvance,onClose}) {
    Object.assign(this,{engine,capture,observe,onAdvance,onClose});
    this.accumulator=0;
    this.action={throttle:0,turn:0,brake:true};
  }

  update(elapsed) {
    if (this.closed||this.engine.status!=='running') return;
    this.accumulator+=elapsed;
    const ticks=Math.floor(this.accumulator/STEP_SECONDS);
    if (ticks) {
      this.accumulator-=ticks*STEP_SECONDS;
      this.engine.advanceSteps(this.action,ticks);
      this.onAdvance();
    }
    if (this.engine.status!=='running') {
      this.deliver();
      return;
    }
    if (this.pending||this.captureFailed||this.latest?.simTick===this.engine.ticks) return;
    void this.sample(performance.now());
  }

  async sample(capturedAt) {
    this.pending=true;
    try {
      const simTick=this.engine.ticks,observation=this.observe();
      const frame=await this.capture();
      if (this.closed) return;
      this.latest={...frame,observationId:frame.key,simTick,observation,capturedAt};
      this.deliver();
    } catch (error) {
      if (!this.closed) {
        this.captureFailed=true;
        this.finish(null,error);
      }
    } finally {
      this.pending=false;
    }
  }

  deliver() {
    if (!this.waiting) return;
    if (this.engine.status!=='running') {
      this.finish({done:true,simTick:this.engine.ticks,observation:this.observe()});
      return;
    }
    const frame=this.latest;
    if (!frame||frame.key===this.lastDelivered||frame.simTick<this.waiting.minTick) return;
    const ageMs=performance.now()-frame.capturedAt;
    this.lastDelivered=frame.key;
    this.finish({...frame,ageMs,done:false});
  }

  finish(frame,error) {
    if (!this.waiting) return;
    const {resolve,reject,timer}=this.waiting;
    this.waiting=null;
    clearTimeout(timer);
    if (error) reject(error);
    else resolve(frame);
  }

  next({minTick=0,timeoutMs=60_000}={}) {
    if (this.closed) return Promise.reject(new Error('实时导航会话已关闭'));
    if (this.waiting) return Promise.reject(new Error('已有一个观测请求在等待'));
    if (!Number.isSafeInteger(minTick)||minTick<0||!Number.isFinite(timeoutMs)||timeoutMs<=0) {
      return Promise.reject(new RangeError('无效的实时观测请求'));
    }
    this.captureFailed=false;
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>this.finish(null,new Error('等待实时观测超时')),timeoutMs);
      this.waiting={minTick,resolve,reject,timer};
      this.deliver();
    });
  }

  act({throttle=0,turn=0,brake=false}={}) {
    if (!Number.isFinite(throttle)||!Number.isFinite(turn)) throw new TypeError('控制量必须是有限数值');
    if (this.closed||this.engine.status!=='running') return {accepted:false,reason:'inactive'};
    this.action={throttle,turn,brake};
    return {accepted:true,nextTick:this.engine.ticks+1};
  }

  close() {
    if (this.closed) return;
    this.closed=true;
    this.finish(null,new Error('实时导航会话已关闭'));
    this.onClose();
  }
}
