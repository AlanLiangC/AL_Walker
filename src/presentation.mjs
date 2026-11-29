// Display interpolation deliberately leaves the 20 Hz rule/sensor state intact.
const blend=(a,b,t)=>a+(b-a)*t;
export function presentationState(engine) {
  return {tick:engine.ticks,player:{...engine.player},actors:engine.actors.map(a=>({...a}))};
}
export function presentationEngine(engine,previous,fraction,step=.05) {
  if (!previous||previous.tick!==engine.ticks-1) return engine;
  const alpha=Math.max(0,Math.min(1,fraction));
  const pose=(before,after)=>{
    if (!before||Math.hypot(after.x-before.x,after.z-before.z)>2) return {...after};
    const result={...after};
    for (const key of ['x','y','z','speed','yawRate']) {
      if (Number.isFinite(before[key])&&Number.isFinite(after[key])) result[key]=blend(before[key],after[key],alpha);
    }
    result.yaw=before.yaw+Math.atan2(Math.sin(after.yaw-before.yaw),Math.cos(after.yaw-before.yaw))*alpha;
    if (Number.isFinite(before.progress)&&Math.abs(after.progress-before.progress)<3)
      result.progress=blend(before.progress,after.progress,alpha);
    return result;
  };
  const view=Object.create(engine);
  const actors=new Map(previous.actors.map(a=>[a.id,a]));
  view.player=pose(previous.player,engine.player);
  view.actors=engine.actors.map(a=>pose(actors.get(a.id),a));
  view.time=Math.max(0,engine.time-step+alpha*step);
  view.presentationTime=view.time;
  return view;
}
