export function drawMap(canvas,scaleLabel,engine,mode) {
  const ratio=Math.min(devicePixelRatio||1,2);
  const w=canvas.clientWidth, h=canvas.clientHeight;
  if (!w || !h) return;
  if (canvas.width!==Math.round(w*ratio) || canvas.height!==Math.round(h*ratio)) {
    canvas.width=Math.round(w*ratio);
    canvas.height=Math.round(h*ratio);
  }
  const ctx=canvas.getContext('2d');
  ctx.setTransform(ratio,0,0,ratio,0,0);
  ctx.fillStyle='#eaf1ef';
  ctx.fillRect(0,0,w,h);
  const p=engine.player;
  const layout=engine.world.layout;
  const limits=engine.world.bounds;
  const s=mode==='overview' ? Math.min(w/(limits.x2-limits.x1+7),h/(limits.z2-limits.z1+7)) : Math.min(w,h)/56;
  const cx=mode==='overview' ? (limits.x1+limits.x2)/2 : p.x;
  const cz=mode==='overview' ? (limits.z1+limits.z2)/2 : p.z;
  const toX=x => (x-cx)*s+w/2;
  const toY=z => (z-cz)*s+h/2;
  const area=(rect,fill) => {
    if (toX(rect.x2)<0||toX(rect.x1)>w||toY(rect.z2)<0||toY(rect.z1)>h) return;
    ctx.fillStyle=fill;
    if (rect.polygon) {
      ctx.beginPath();
      for (const [i,[x,z]] of rect.polygon.entries()) ctx[i?'lineTo':'moveTo'](toX(x),toY(z));
      ctx.closePath();
      ctx.fill();
      return;
    }
    ctx.fillRect(toX(rect.x1),toY(rect.z1),(rect.x2-rect.x1)*s,(rect.z2-rect.z1)*s);
  };
  const grid=10;
  ctx.strokeStyle='#dce6e3';
  ctx.lineWidth=1;
  ctx.beginPath();
  for (let x=Math.ceil((cx-w/(2*s))/grid)*grid;toX(x)<=w;x+=grid) { ctx.moveTo(toX(x),0); ctx.lineTo(toX(x),h); }
  for (let z=Math.ceil((cz-h/(2*s))/grid)*grid;toY(z)<=h;z+=grid) { ctx.moveTo(0,toY(z)); ctx.lineTo(w,toY(z)); }
  ctx.stroke();
  for (const item of layout.zones) area(item,'#e6dcce');
  for (const item of layout.water) area(item,'#b4d6dc');
  if (layout.native) {
    for (const road of layout.native.roadStrips) area(road,'#c8d6d9');
    const pedestrian=layout.native.walkways.length?layout.native.walkways:layout.native.navmesh;
    for (const path of pedestrian) if (path.area!==3) area(path,'#f5faf8');
  } else if (layout.authored) {
    ctx.lineWidth=2.7*s;
    ctx.strokeStyle='#f5faf8';
    for (const path of layout.authored.sidewalks) {
      ctx.beginPath();
      for (const [i,[x,z]] of path.entries()) ctx[i?'lineTo':'moveTo'](toX(x),toY(z));
      ctx.stroke();
    }
  } else {
    for (const edge of layout.edges) {
      const a=layout.nodes[edge.from],b=layout.nodes[edge.to];
      area({x1:a.x-1.7,z1:a.z-1.7,x2:b.x+1.7,z2:b.z+1.7},'#f5faf8');
    }
  }
  if (!layout.native) for (const road of (layout.authored?.strips??layout.roads)) area(road,'#c8d6d9');
  for (const lane of layout.cycleLanes) area(lane,'#abd3c9');
  for (const crossing of layout.crossings) {
    const signal=engine.world.crossingSignal(engine.time,crossing).state;
    area(crossing,({walk:'#84baad',stop:'#d7a195',yield:'#d8bc89','full-stop':'#d3a46d'})[signal]);
  }
  for (const item of layout.buildings) area(item,'#aabbbf');
  for (const item of layout.barriers) area(item,'#d4a178');
  const points=engine.task.points;
  ctx.beginPath();
  points.forEach(([x,z],i) => ctx[i?'lineTo':'moveTo'](toX(x),toY(z)));
  ctx.strokeStyle='#f6fffd';
  ctx.lineWidth=7;
  ctx.lineJoin='round';
  ctx.lineCap='round';
  ctx.stroke();
  ctx.strokeStyle='#207668';
  ctx.lineWidth=4;
  ctx.stroke();
  const dot=(point,r,fill,outline) => {
    ctx.beginPath();
    ctx.arc(toX(point[0]),toY(point[1]),r,0,Math.PI*2);
    ctx.fillStyle=fill;
    ctx.fill();
    ctx.strokeStyle=outline;
    ctx.lineWidth=1.5;
    ctx.stroke();
  };
  dot(points[0],4,'#f6fffd','#407c75');
  dot(points.at(-1),5,'#207668','#f6fffd');
  for (const [i,{point}] of (engine.task.checkpoints??[]).entries()) {
    dot(point,i===engine.checkpointsPassed?5:3.5,i<engine.checkpointsPassed?'#207668':'#f6fffd','#207668');
  }
  for (const actor of engine.actors) {
    const color=actor.kind==='pedestrian' ? '#738c93' : '#ab7944';
    dot([actor.x,actor.z],actor.kind==='car'||actor.kind==='van' ? 2.5 : 1.7,color,'#f6fffd');
  }
  ctx.save();
  ctx.translate(toX(p.x),toY(p.z));
  ctx.rotate(p.yaw);
  ctx.beginPath();
  ctx.moveTo(0,-8); ctx.lineTo(5.1,5.4); ctx.lineTo(0,3.2); ctx.lineTo(-5.1,5.4); ctx.closePath();
  ctx.fillStyle='#193942';
  ctx.strokeStyle='#f3fcf5';
  ctx.lineWidth=2;
  ctx.fill();
  ctx.stroke();
  ctx.restore();
  const meters=mode==='overview'?20:10;
  scaleLabel.textContent=meters+' m';
  scaleLabel.style.setProperty('--scale',meters*s+'px');
}
