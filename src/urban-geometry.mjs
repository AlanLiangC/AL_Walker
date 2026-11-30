import { Mesh } from './geometry.mjs';
import { material as m } from './materials.mjs';
import { randomSource } from './math.mjs';
import { layoutClass as label } from './render-layout.mjs';

const paint=(mesh,area,y,color,finish)=>mesh.flat(area.x1,area.z1,area.x2,area.z2,y,color,finish);

function street(mesh,road,roads,groundedMarkings) {
  paint(mesh,road,.002,'#515960',m.asphalt);
  if (road.cycle) paint(mesh,road.cycle,groundedMarkings ? .0024 : .013,'#4d8471',m.asphalt);
  const horizontal=road.axis==='h';
  const a=horizontal?road.x1:road.z1;
  const b=horizontal?road.x2:road.z2;
  const at=(x1,x2,z1,z2,y,tint)=>horizontal?mesh.flat(x1,z1,x2,z2,y,tint,m.roadPaint)
    :mesh.flat(z1,x1,z2,x2,y,tint,m.roadPaint);
  for (let p=a+1.3;p<b-2.6;p+=5.25) {
    if (roads.some(other=>other.axis!==road.axis&&Math.abs(other.center-p)<other.width*.5+3)) continue;
    const paintHeight=groundedMarkings ? .0028 : .023;
    at(p,p+2.6,road.center-.043,road.center+.043,paintHeight,'#d7ae60');
    for (const side of [-1,1]) {
      const edge=road.center+side*(road.width/2-.18);
      at(p-.55,p+3.9,edge-.023,edge+.023,groundedMarkings ? paintHeight : .024,'#d9d7be');
    }
  }
}

function curbside(mesh,road,layout) {
  const horizontal=road.axis==='h';
  const [first,last]=horizontal?[road.x1,road.x2]:[road.z1,road.z2];
  const [lo,hi]=horizontal?['x1','x2']:['z1','z2'];
  const setbacks=[
    ...layout.crossings.filter(c=>c.road===road.id).map(c=>[c[lo]-.68,c[hi]+.68]),
    ...layout.roads.filter(r=>r.axis!==road.axis).map(r=>[r[lo]-2.4,r[hi]+2.4]),
  ].sort((a,b)=>a[0]-b[0]);
  for (const side of [-1,1]) {
    const edge=side<0?Math.min(road[horizontal?'z1':'x1'],road.cycle?.[horizontal?'z1':'x1']??Infinity):
      Math.max(road[horizontal?'z2':'x2'],road.cycle?.[horizontal?'z2':'x2']??-Infinity);
    const at=(a,b,near,far,y,color,finish)=>horizontal?
      mesh.block(a,-.012,near,b,y,far,color,finish):
      mesh.block(near,-.012,a,far,y,b,color,finish);
    const alongside=(a,b)=>{
      if (b-a<.35) return;
      for (let start=a;start<b-.10;start+=1.23) {
        at(start,Math.min(b,start+1.21),Math.min(edge,edge+side*.21),Math.max(edge,edge+side*.21),
          .052,'#a3a095',m.concrete);
      }
      const near=edge+side*.21, far=edge+side*1.64;
      at(a,b,Math.min(near,far),Math.max(near,far),.034,'#b1aea4',m.paving);
    };
    let p=first;
    for (const [a,b] of setbacks) {
      alongside(p,Math.min(a,last));
      p=Math.max(p,b);
    }
    alongside(p,last);
  }
}

function facade(mesh,b,rng,pbr) {
  const {x1,x2,z1,z2,height}=b;
  const finish=height>13?m.concrete:m.brick;
  mesh.block(x1,0,z1,x2,height,z2,b.color,finish);
  mesh.block(x1-.085,height-.20,z1-.085,x2+.085,height+.15,z2+.085,'#a89b8c',m.concrete);
  if (b.storefront) mesh.block(x1+.4,2.5,z2-.10,x2-.4,2.77,z2+.45,'#5c6b6c',m.metal);
  const glass=['#526971','#58757b','#849394','#706f66'];
  const storeys=pbr&&b.storefront ? 3.75 : 1.15;
  for (const side of [-1,1]) {
    const x=side===1?x2:x1,z=side===1?z2:z1;
    if (pbr) {
      const face=z+side*.045;
      const end=x+side*.045;
      mesh.block(x1,.02,face-.035,x2,.32,face+.035,'#706c66',m.metal);
      mesh.block(end-.035,.02,z1,end+.035,.32,z2,'#706c66',m.metal);
      if (b.storefront) {
        for (let p=x1+.38;p+1.48<x2-.33;p+=1.66) {
          mesh.block(p,.19,face-.035,p+1.48,2.43,face+.035,'#323438',m.enamel);
          mesh.block(p+.06,.28,face+side*.029-.012,p+1.42,2.24,face+side*.029+.012,'#716d59',m.glass);
          const lip=face+side*.054;
          mesh.block(p+.05,2.255,lip-.024,p+1.43,2.29,lip+.024,'#c8a273',m.emitter);
          mesh.block(p+.72,.23,lip-.025,p+.75,2.39,lip+.025,'#34383a',m.metal);
        }
        mesh.block(x1+.18,2.59,face-.09,x2-.18,2.69,face+.09,'#b9a193',m.concrete);
      }
    }
    for (let y=storeys;y<height-1.25;y+=2.6) {
      const lo=y-.06,hi=y+1.08;
      for (let p=x1+.7;p<x2-1.6;p+=2) {
        const tint=glass[Math.floor(rng()*glass.length)];
        mesh.block(p-.07,lo,Math.min(z,z+side*.06),p+1.23,hi+.07,Math.max(z,z+side*.06),'#8e8e81',m.metal);
        mesh.block(p,y,z+side*.08-.01,p+1.15,hi,z+side*.08+.01,tint,m.glass);
        if (pbr) {
          const face=z+side*.095;
          mesh.block(p+.555,y,face-.025,p+.59,hi,face+.025,'#292e30',m.metal);
          mesh.block(p-.085,y-.105,face-.065,p+1.24,y-.045,face+.065,'#c5b9a0',m.concrete);
        }
      }
      for (let p=z1+.7;p<z2-1.6;p+=2) {
        const tint=glass[Math.floor(rng()*glass.length)];
        mesh.block(x+side*.08-.01,y,p,x+side*.08+.01,hi,p+1.15,tint,m.glass);
        if (pbr) {
          const face=x+side*.095;
          mesh.block(face-.025,y,p+.555,face+.025,hi,p+.59,'#292e30',m.metal);
          mesh.block(face-.065,y-.105,p-.085,face+.065,y-.045,p+1.24,'#c5b9a0',m.concrete);
        }
      }
    }
  }
}

function neighborhoodBackdrop(mesh,bounds,rng) {
  const tones=['#53545b','#6a605a','#77746e','#4b5356'];
  for (const side of [-1,1]) {
    const outerX=side===-1?bounds.x1:bounds.x2;
    const outerZ=side===-1?bounds.z1:bounds.z2;
    for (const horizontal of [true,false]) {
      const [first,last]=horizontal?[bounds.x1,bounds.x2]:[bounds.z1,bounds.z2];
      for (let step=first-7;step<last+9;step+=10+rng()*9) {
        const along=step+rng()*3;
        const across=(horizontal?outerZ:outerX)+side*(7+rng()*7);
        const x=horizontal?along:across,z=horizontal?across:along;
        const width=5+rng()*6,depth=5+rng()*5;
        facade(mesh,{x1:x-width/2,x2:x+width/2,z1:z-depth/2,z2:z+depth/2,
          height:4.4+rng()*16,color:tones[Math.floor(rng()*tones.length)]},rng,false);
      }
    }
  }
}

function tree(mesh,item,rand) {
  const {x,z,scale:s}=item;
  mesh.cylinder(x,z,0,3.8*s,.19*s,.09*s,'#796a54',9,m.bark);
  for (let i=0;i<10;i++) {
    const angle=i*2.4+rand()*.65;
    const ring=.6+rand()*.98;
    const tx=x+Math.cos(angle)*ring*s,tz=z+Math.sin(angle)*ring*s;
    mesh.tube([x,1.7*s,z],[tx,(2.65+i*.13)*s,tz],.061*s,.022*s,'#796a54',6,m.bark);
    for (let curl=0;curl<4;curl++) {
      const a=angle+curl*1.2;
      const dx=Math.cos(a)*(.7+rand()*.30)*s,dz=Math.sin(a)*(.64+rand()*.30)*s;
      const top=(3.65+i*.16+rand()*.54)*s;
      const shade=['#b4c4a7','#d0c990','#a5c99a','#d0d9aa'][curl];
      mesh.surface([tx-dx,top,tz-dz],[tx+dx,top,tz+dz],[tx+dx,top-s*.92,tz+dz],[tx-dx,top-s*.92,tz-dz],
        shade,m.leaves,[[.02,.015],[.405,.015],[.405,.91],[.02,.91]]);
    }
  }
}

function prop(mesh,item) {
  const {x1,x2,z1,z2,height,kind,color}=item;
  const x=(x1+x2)/2,z=(z1+z2)/2;
  if (kind==='shelter'||kind==='stall') {
    const tone=kind==='stall'?'#9e5744':'#46636c';
    for (const px of [x1+.1,x2-.1]) for (const pz of [z1+.1,z2-.1]) {
      mesh.cylinder(px,pz,0,height-.08,.057,.045,'#4b5658',8,m.metal);
    }
    mesh.block(x1-.12,height-.20,z1-.13,x2+.12,height,z2+.13,tone,m.enamel);
    mesh.block(x1,kind==='stall'?.72:.49,z2-.20,x2,kind==='stall'?.86:.56,z2,color,m.brick);
    if (kind==='shelter') mesh.block(x1,.73,z2-.11,x2,height-.18,z2-.05,'#6b7d7c',m.glass);
  } else if (kind==='bench') {
    mesh.block(x1,.32,z1,x2,.45,z2-.13,'#93795e',m.bark);
    mesh.block(x1,.44,z2-.17,x2,height,z2,'#a58564',m.bark);
    for (const dx of [-.51,.51]) mesh.block(x+dx-.045,0,z1+.07,x+dx+.045,.42,z2-.08,'#343f40',m.metal);
  } else if (kind==='planter') {
    mesh.block(x1,0,z1,x2,.37,z2,'#a79b86',m.concrete);
    for (const dx of [-.56,0,.56]) mesh.crown(x+dx,z,.36,.36,.55,'#587451');
  } else if (kind==='barrier') {
    mesh.block(x1,.26,z1,x2,height,z2,color,m.enamel);
    const alongX=x2-x1>z2-z1;
    const start=alongX?x1:z1,end=alongX?x2:z2;
    for (let p=start+.16;p<end-.23;p+=.49) {
      if (alongX) mesh.block(p,.71,z1-.012,p+.18,.92,z2+.012,'#e7c476',m.emitter);
      else mesh.block(x1-.012,.71,p,x2+.012,.92,p+.18,'#e7c476',m.emitter);
    }
  } else mesh.block(x1,0,z1,x2,height,z2,color,m.concrete);
}

function crossingPaint(mesh,c,road,groundedMarkings) {
  const horizontal=road.axis==='h';
  const tint=c.mode==='guard'?'#e3c35e':'#e4e3d1';
  const stripe=groundedMarkings ? .0032 : .029;
  const line=groundedMarkings ? .0031 : .026;
  if (horizontal) {
    for (let p=c.z1+.2;p<c.z2-.35;p+=.68) mesh.flat(c.x1+.12,p,c.x2-.12,p+.32,stripe,tint,m.roadPaint);
    for (const z of [c.z1-.48,c.z2+.48]) mesh.flat(c.x1,z-.082,c.x2,z+.082,line,'#e0b56d',m.roadPaint);
  } else {
    for (let p=c.x1+.2;p<c.x2-.35;p+=.68) mesh.flat(p,c.z1+.12,p+.32,c.z2-.12,stripe,tint,m.roadPaint);
    for (const x of [c.x1-.48,c.x2+.48]) mesh.flat(x-.082,c.z1,x+.082,c.z2,line,'#e0b56d',m.roadPaint);
  }
}

function signage(mesh,layout,semantic) {
  const posts=layout.posts;
  for (const post of posts) {
    const {x,z,crossing}=post;
    const y=layout.surfaceAt(x,z);
    const type=layout.crossings.find(c=>c.id===crossing).mode;
    mesh.semantic=semantic?label.pole:0;
    mesh.cylinder(x,z,y,2.65,.08,.065,'#5d6262',9,m.metal);
    const colors={signal:'#334740',guard:'#b09853',stop:'#b93f31',yield:'#e0bb74'};
    mesh.semantic=semantic?(type==='stop'||type==='yield'?label.sign:label.signal):0;
    if (type==='stop') {
      mesh.tube([x,y+2.23,z-.045],[x,y+2.23,z+.045],.26,.26,colors[type],8,m.emitter);
      if (!layout.authored) {
        mesh.block(x-.12,y+2.205,z-.052,x+.12,y+2.254,z+.052,'#f4e9ce',m.emitter);
      } else {
        const glyphs=[
          [[0,0,3],[0,1,1],[0,2,3],[2,3,3],[0,4,3]],
          [[0,0,3],[1,1,2],[1,2,2],[1,3,2],[1,4,2]],
          [[0,0,3],[0,1,1],[2,1,3],[0,2,1],[2,2,3],[0,3,1],[2,3,3],[0,4,3]],
          [[0,0,3],[0,1,1],[2,1,3],[0,2,3],[0,3,1],[0,4,1]],
        ];
        for (const [i,glyph] of glyphs.entries()) for (const [a,row,b] of glyph) {
          const start=x-.166+i*.085,base=y+2.285-row*.024;
          mesh.block(start+a*.020,base,z-.052,start+b*.020,base+.018,z+.052,'#f4e9ce',m.roadPaint);
        }
      }
    } else mesh.block(x-.15,y+2.11,z-.15,x+.15,y+2.60,z+.15,colors[type],m.metal);
  }
}

function authoredMesh(layout,signMesh,semantic,overlay) {
  const mesh=new Mesh();
  const mark=value=>{ mesh.semantic=semantic?value:0; };
  const top=([x,z],offset=0)=>[x,layout.surfaceAt(x,z)+offset,z];
  if (!overlay) {
    const {columns,rows,cell,surface}=layout.authored;
    const stride=4;
    for (let row=0;row<rows-stride;row+=stride) for (let col=0;col<columns-stride;col+=stride) {
      if (!surface[(row+2)*columns+col+2]) continue;
      const x=layout.bounds.x1+col*cell,z=layout.bounds.z1+row*cell,d=cell*stride;
      const road=layout.roadAt(x+d/2,z+d/2);
      mark(road?label.road:label.sidewalk);
      mesh.quad(top([x,z]),top([x+d,z]),top([x+d,z+d]),top([x,z+d]),
        road?'#51545b':'#ada393',1,road?m.asphalt:m.paving);
    }
    for (const item of layout.colliders) {
      mark(item.kind==='building'?label.building:label.wall);
      const {x1,z1,x2,z2,y,height,polygon}=item;
      const roof=Math.min(height,item.kind==='building'?9:3.8);
      if (!polygon) {
        mesh.block(x1,y,z1,x2,y+roof,z2,'#8c7d6b',m.concrete);
        continue;
      }
      for (let i=0;i<polygon.length;i++) {
        const [a,b]=polygon[i],[c,d]=polygon[(i+1)%polygon.length];
        mesh.quad([a,y,b],[c,y,d],[c,y+roof,d],[a,y+roof,b],'#8c7d6b',1,m.concrete);
      }
    }
  }
  mark(label.road);
  for (const {polygon} of layout.crossings) {
    const [a,b,c,d]=polygon;
    const length=Math.hypot(a[0]-b[0],a[1]-b[1]);
    const mix=(p,q,t)=>p.map((v,i)=>v+(q[i]-v)*t);
    for (let u=.16;u<length-.4;u+=.64) {
      const lo=u/length,hi=(u+.28)/length;
      mesh.quad(top(mix(a,b,lo),.011),top(mix(d,c,lo),.011),top(mix(d,c,hi),.011),top(mix(a,b,hi),.011),
        '#e9e4d6',1,m.roadPaint);
    }
  }
  signage(signMesh??mesh,layout,semantic);
  return mesh;
}

export function urbanMesh(layout,{ groundedMarkings=false,signMesh,semantic=false,pbr=false,externalFrontage=false,streetKit=false }={}) {
  if(layout.native) {
    const mesh=new Mesh();
    const surface=(area,color,finish,semanticId)=>{
      const top=area.polygon.map(([x,z])=>[x,layout.surfaceAt(x,z),z]);
      mesh.semantic=semantic?semanticId:0;
      for(let i=1;i+1<top.length;i++)mesh.triangle(top[0],top[i],top[i+1],color,1,finish);
    };
    for(const road of layout.native.roadStrips)surface(road,'#565d61',m.asphalt,label.road);
    if(layout.native.walkways.length) {
      for(const sidewalk of layout.native.walkways)surface(sidewalk,'#adb0ad',m.paving,label.sidewalk);
    } else {
      for(const area of layout.native.navmesh) {
        if(area.area===3)continue;
        surface(area,area.area===4?'#87916a':'#adb0ad',area.area===4?m.grass:m.paving,label.sidewalk);
      }
    }
    for(const building of layout.buildings) {
      mesh.semantic=semantic?label.building:0;
      mesh.block(building.x1,building.y,building.z1,building.x2,building.y+building.height,building.z2,'#afb4b6',m.concrete);
    }
    return mesh;
  }
  if (layout.authored) return authoredMesh(layout,signMesh,semantic,pbr);
  const mesh=new Mesh();
  const mark=value=>{ mesh.semantic=semantic?value:0; };
  const rng=randomSource(layout.seed^0x89ee3);
  const {bounds,nodes,edges,roads}=layout;
  mark(label.terrain);
  mesh.flat(bounds.x1-115,bounds.z1-105,bounds.x2+115,bounds.z2+105,-.077,'#7e8865',m.grass);
  const pavedBlock=streetKit&&['commercial','transit','clinic','market','works'].includes(layout.family.facility);
  paint(mesh,bounds,-.045,pavedBlock?'#b1afa7':layout.family.density>5?'#96998d':'#778d64',
    pavedBlock?m.paving:layout.family.density>5?m.concrete:m.grass);
  if (streetKit) {
    for (const building of layout.buildings) {
      mesh.flat(building.x1-.46,building.z1-.46,building.x2+.46,building.z2+.46,-.017,'#a8a493',m.paving);
    }
    if (pavedBlock) for (const {x,z,scale:s} of layout.trees) {
      // Keep planted soil & cast-iron curb border around existing trees; navigation and colliders unchanged.
      const r=.76*s;
      mesh.flat(x-r,z-r,x+r,z+r,-.031,'#3e4633',m.grass);
      for (const side of [-1,1]) {
        mesh.block(x-r-.07,-.04,z+side*r-.05,x+r+.07,.045,z+side*r+.05,'#4c5052',m.concrete);
        mesh.block(x+side*r-.05,-.04,z-r,x+side*r+.05,.045,z+r,'#4c5052',m.concrete);
      }
    }
  }
  mark(label.sidewalk);
  const pathColor=layout.family.surface==='brick'?'#c3a487':'#c7c4b0';
  const pathMaterial=streetKit&&layout.family.surface==='brick'?m.streetBrick:m[layout.family.surface];
  for (const {x,z} of nodes) mesh.flat(x-2.5,z-2.5,x+2.5,z+2.5,-.005,pathColor,pathMaterial);
  for (const edge of edges) {
    const a=nodes[edge.from],b=nodes[edge.to];
    mesh.flat(a.x-1.85,a.z-1.85,b.x+1.85,b.z+1.85,-.008,pathColor,pathMaterial);
  }
  for (const zone of layout.zones) paint(mesh,zone,-.002,'#ab9980',m.paving);
  mark(label.road);
  for (const road of roads) street(mesh,road,roads,groundedMarkings);
  for (const c of layout.crossings) crossingPaint(mesh,c,roads.find(r=>r.id===c.road),groundedMarkings);
  if (streetKit) for (const road of roads) curbside(mesh,road,layout);
  mark(label.terrain);
  for (const water of layout.water) {
    paint(mesh,water,-.024,'#224a59',m.water);
    if (streetKit) {
      // Sleek granite promenade coping along water edges (inside water footprint so traversability is unchanged)
      const c=.26;
      mesh.block(water.x1,-.04,water.z1,water.x2,.07,water.z1+c,'#9c9990',m.concrete);
      mesh.block(water.x1,-.04,water.z2-c,water.x2,.07,water.z2,'#9c9990',m.concrete);
      mesh.block(water.x1,-.04,water.z1,water.x1+c,.07,water.z2,'#9c9990',m.concrete);
      mesh.block(water.x2-c,-.04,water.z1,water.x2,.07,water.z2,'#9c9990',m.concrete);
    }
  }
  mark(label.sidewalk);
  for (const area of layout.restricted) paint(mesh,area,-.004,'#b9856a',m.concrete);
  mark(label.building);
  for (const item of streetKit?[]:layout.buildings) {
    if (externalFrontage&&item.storefront) continue;
    facade(mesh,item,rng,pbr);
  }
  if (pbr&&!streetKit) neighborhoodBackdrop(mesh,bounds,randomSource(layout.seed^0xa127fd));
  mark(label.vegetation);
  if (!streetKit) for (const item of layout.trees) tree(mesh,item,rng);
  for (const item of [...layout.props,...layout.barriers]) {
    if (streetKit&&['bench','planter','bin'].includes(item.kind)) continue;
    mark(item.kind==='barrier'?label.fence:item.kind==='stall'||item.kind==='shelter'?label.building:label.wall);
    prop(mesh,item);
  }
  signage(signMesh??mesh,layout,semantic);
  mark(label.pole);
  for (const [x,z] of streetKit?[]:layout.lamps) {
    mesh.cylinder(x,z,0,4.55,.065,.045,'#536265',10,m.metal);
    mesh.block(x-.10,4.51,z-.64,x+.10,4.65,z+.12,'#bcb8a9',m.streetlamp);
  }
  return mesh;
}
