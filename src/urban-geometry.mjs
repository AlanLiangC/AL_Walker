import { Mesh } from './geometry.mjs';
import { material as m } from './materials.mjs';
import { randomSource } from './math.mjs';
import { layoutClass as label } from './render-layout.mjs';

const paint=(mesh,area,y,color,finish)=>mesh.flat(area.x1,area.z1,area.x2,area.z2,y,color,finish);

function street(mesh,road,roads,groundedMarkings) {
  paint(mesh,road,.002,'#515960',m.asphalt);
  if (road.bays) {
    for (const bay of road.bays) {
      paint(mesh,bay,.0021,'#495158',m.asphalt);
      const y=groundedMarkings ? .0030 : .024;
      const tone=bay.kind==='bus'?'#e0b64e':'#d99b44';
      // Bold curbside bay perimeter stripes
      const b=0.11;
      mesh.flat(bay.x1,bay.z1,bay.x2,bay.z1+b,y,tone,m.roadPaint);
      mesh.flat(bay.x1,bay.z2-b,bay.x2,bay.z2,y,tone,m.roadPaint);
      mesh.flat(bay.x1,bay.z1,bay.x1+b,bay.z2,y,tone,m.roadPaint);
      mesh.flat(bay.x2-b,bay.z1,bay.x2,bay.z2,y,tone,m.roadPaint);
    }
  }
  if (road.cycle) paint(mesh,road.cycle,groundedMarkings ? .0024 : .013,'#447a69',m.asphalt);
  const horizontal=road.axis==='h';
  const a=horizontal?road.x1:road.z1;
  const b=horizontal?road.x2:road.z2;
  const at=(x1,x2,z1,z2,y,tint,finish=m.roadPaint)=>horizontal?mesh.flat(x1,z1,x2,z2,y,tint,finish)
    :mesh.flat(z1,x1,z2,x2,y,tint,finish);
  const paintHeight=groundedMarkings ? .0029 : .023;
  const nearJunction=p=>roads.some(other=>other.axis!==road.axis&&Math.abs(other.center-p)<other.width*.5+3.2);
  let idx=0;
  for (let p=a+1.3;p<b-2.6;p+=5.25,idx++) {
    if (nearJunction(p)) continue;
    if (road.medianWidth&&road.medianWidth>0) {
      for (const s of [-1,1]) {
        const off=s*(road.medianWidth/2+.16);
        at(p-.4,p+4.6,road.center+off-.042,road.center+off+.042,paintHeight,'#d7ae60');
      }
    } else {
      at(p,p+2.6,road.center-.045,road.center+.045,paintHeight,'#d7ae60');
    }
    for (const side of [-1,1]) {
      const edge=road.center+side*(road.width/2-.18);
      at(p-.55,p+3.9,edge-.025,edge+.025,groundedMarkings ? paintHeight : .024,'#d9d7be');
    }
    // Crisp directional lane arrows every ~16m away from junctions
    if (idx%3===1&&!nearJunction(p+2.5)&&road.width>=5.4) {
      for (const side of [-1,1]) {
        const laneC=road.center+side*road.width*.25;
        const dir=side; // right-hand traffic direction along road
        const cx=p+1.3;
        at(cx-.95,cx+.55,laneC-.065,laneC+.065,paintHeight+.0002,'#dbd8c7');
        const tip=cx+dir*.85;
        const base=cx+dir*.32;
        if (horizontal) {
          mesh.triangle([tip,paintHeight+.0003,laneC],[base,paintHeight+.0003,laneC-.26],[base,paintHeight+.0003,laneC+.26],'#dbd8c7',1,m.roadPaint);
        } else {
          mesh.triangle([laneC,paintHeight+.0003,tip],[laneC-.26,paintHeight+.0003,base],[laneC+.26,paintHeight+.0003,base],'#dbd8c7',1,m.roadPaint);
        }
      }
    }
    // Periodic cast-iron roadway manhole covers
    if (idx%4===2) {
      const mx=p+1.2, mz=road.center+road.width*.22;
      at(mx-.32,mx+.32,mz-.32,mz+.32,paintHeight+.0001,'#2d3134',m.metal);
      at(mx-.25,mx+.25,mz-.25,mz+.25,paintHeight+.0003,'#3c4145',m.metal);
    }
    // Crisp white bike-lane buffer dash & diamond stencil along cycle lane
    if (road.cycle) {
      const cCenter=horizontal?(road.cycle.z1+road.cycle.z2)/2:(road.cycle.x1+road.cycle.x2)/2;
      const cEdge=cCenter>road.center?road.center+road.width/2:road.center-road.width/2;
      at(p-.2,p+3.2,cEdge-.038,cEdge+.038,paintHeight+.0001,'#e2e2d4');
      if (idx%2===0) {
        // Bike-lane diamond + wheel pictogram
        at(p+.8,p+1.55,cCenter-.04,cCenter+.04,paintHeight+.0002,'#e2e2d4');
        at(p+.65,p+.92,cCenter-.16,cCenter+.16,paintHeight+.0002,'#e2e2d4');
        at(p+1.45,p+1.72,cCenter-.16,cCenter+.16,paintHeight+.0002,'#e2e2d4');
      }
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
      // Roadside cast-iron storm drain grates flush along gutter edge
      for (let g=a+3.0;g<b-3.0;g+=11.5) {
        const gNear=edge-side*.36, gFar=edge-side*.04;
        if (horizontal) {
          mesh.flat(g-.34,Math.min(gNear,gFar),g+.34,Math.max(gNear,gFar),.0032,'#262b2e',m.metal);
          for (let s=-.24;s<=.25;s+=.12) {
            mesh.flat(g+s-.025,Math.min(gNear,gFar)+.04,g+s+.025,Math.max(gNear,gFar)-.04,.0036,'#111416',m.metal);
          }
        } else {
          mesh.flat(Math.min(gNear,gFar),g-.34,Math.max(gNear,gFar),g+.34,.0032,'#262b2e',m.metal);
          for (let s=-.24;s<=.25;s+=.12) {
            mesh.flat(Math.min(gNear,gFar)+.04,g+s-.025,Math.max(gNear,gFar)-.04,g+s+.025,.0036,'#111416',m.metal);
          }
        }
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
  } else if (kind==='bollard') {
    mesh.cylinder(x,z,0,height,.09,.08,'#3b4246',10,m.metal);
    mesh.cylinder(x,z,height*.72,height*.12,.094,.094,'#e4dcbf',10,m.emitter);
  } else if (kind==='cone') {
    mesh.block(x-.18,0,z-.18,x+.18,.04,z+.18,'#262a2c',m.plain);
    mesh.cylinder(x,z,.04,height-.04,.13,.04,'#df5422',10,m.enamel);
    mesh.cylinder(x,z,height*.45,.10,.09,.08,'#f2f0e6',10,m.emitter);
  } else if (kind==='cafe_table') {
    mesh.cylinder(x,z,0,.74,.05,.04,'#394044',8,m.metal);
    mesh.cylinder(x,z,.74,.05,.42,.42,'#d4cab8',12,m.concrete);
    mesh.cylinder(x,z,.79,height-1.05,.025,.025,'#6b4f35',8,m.bark);
    mesh.cylinder(x,z,height-.34,.34,.85,.08,'#d7cfb8',8,m.enamel);
  } else if (kind==='kiosk') {
    mesh.block(x1,0,z1,x2,height-.22,z2,'#284239',m.enamel);
    mesh.block(x1-.1,height-.22,z1-.1,x2+.1,height,z2+.1,'#2d3538',m.metal);
    mesh.block(x1+.15,.95,z1-.02,x2-.15,height-.45,z1+.04,'#7a9195',m.glass);
  } else if (kind==='bike_rack') {
    const alongX=x2-x1>=z2-z1;
    for (let k=-1;k<=1;k++) {
      const cx=alongX?x+k*.55:x, cz=alongX?z:z+k*.55;
      mesh.block(cx-(alongX?.03:.28),0,cz-(alongX?.28:.03),cx+(alongX?.03:.28),height*.85,cz+(alongX?.28:.03),'#4a5358',m.metal);
    }
  } else if (kind==='utility_box') {
    mesh.block(x1,0,z1,x2,.14,z2,'#9b9990',m.concrete);
    mesh.block(x1+.03,.14,z1+.03,x2-.03,height,z2-.03,'#6f7b74',m.metal);
  } else if (kind==='parked_van') {
    mesh.block(x1,.24,z1,x2,height*.52,z2,color||'#c8ccd0',m.enamel);
    mesh.block(x1+.08,height*.52,z1+.08,x2-.08,height,z2-.08,color||'#c8ccd0',m.enamel);
  } else mesh.block(x1,0,z1,x2,height,z2,color,m.concrete);
}

function crossingPaint(mesh,c,road,groundedMarkings) {
  const horizontal=road.axis==='h';
  const tint=c.mode==='guard'?'#e3c35e':'#e4e3d1';
  const stripe=groundedMarkings ? .0036 : .029;
  const line=groundedMarkings ? .0033 : .026;
  const tactileY=groundedMarkings ? .0042 : .031;
  if (horizontal) {
    for (let p=c.z1+.2;p<c.z2-.35;p+=.68) mesh.flat(c.x1+.12,p,c.x2-.12,p+.32,stripe,tint,m.roadPaint);
    for (const z of [c.z1-.48,c.z2+.48]) mesh.flat(c.x1,z-.082,c.x2,z+.082,line,'#e0b56d',m.roadPaint);
    // Tactile yellow blister paving pads at both crosswalk curb entrances
    for (const tz of [c.z1-.66,c.z2+.16]) {
      mesh.flat(c.x1+.18,tz,c.x2-.18,tz+.48,tactileY,'#d8b343',m.roadPaint);
      for (let r=0.08;r<0.44;r+=0.14) {
        mesh.flat(c.x1+.24,tz+r,c.x2-.24,tz+r+.045,tactileY+.0006,'#ba942b',m.roadPaint);
      }
    }
    // Stop bar or yield shark's teeth ahead of crosswalk on approaching lanes
    const midZ=(road.z1+road.z2)/2;
    if (c.mode==='yield') {
      for (const [sx,zA,zB,dir] of [[c.x1-1.35,road.z1+.25,midZ-.15,1],[c.x2+1.35,midZ+.15,road.z2-.25,-1]]) {
        for (let q=zA+.22;q<zB-.22;q+=.62) {
          mesh.triangle([sx+dir*.42,line,q],[sx,line,q-.20],[sx,line,q+.20],'#e3e1d0',1,m.roadPaint);
        }
      }
    } else {
      mesh.flat(c.x1-1.45,road.z1+.16,c.x1-1.08,midZ-.10,line,'#e3e1d0',m.roadPaint);
      mesh.flat(c.x2+1.08,midZ+.10,c.x2+1.45,road.z2-.16,line,'#e3e1d0',m.roadPaint);
    }
  } else {
    for (let p=c.x1+.2;p<c.x2-.35;p+=.68) mesh.flat(p,c.z1+.12,p+.32,c.z2-.12,stripe,tint,m.roadPaint);
    for (const x of [c.x1-.48,c.x2+.48]) mesh.flat(x-.082,c.z1,x+.082,c.z2,line,'#e0b56d',m.roadPaint);
    // Tactile yellow blister paving pads at both crosswalk curb entrances
    for (const tx of [c.x1-.66,c.x2+.16]) {
      mesh.flat(tx,c.z1+.18,tx+.48,c.z2-.18,tactileY,'#d8b343',m.roadPaint);
      for (let r=0.08;r<0.44;r+=0.14) {
        mesh.flat(tx+r,c.z1+.24,tx+r+.045,c.z2-.24,tactileY+.0006,'#ba942b',m.roadPaint);
      }
    }
    const midX=(road.x1+road.x2)/2;
    if (c.mode==='yield') {
      for (const [sz,xA,xB,dir] of [[c.z1-1.35,road.x1+.25,midX-.15,1],[c.z2+1.35,midX+.15,road.x2-.25,-1]]) {
        for (let q=xA+.22;q<xB-.22;q+=.62) {
          mesh.triangle([q,line,sz+dir*.42],[q-.20,line,sz],[q+.20,line,sz],'#e3e1d0',1,m.roadPaint);
        }
      }
    } else {
      mesh.flat(road.x1+.16,c.z1-1.45,midX-.10,c.z1-1.08,line,'#e3e1d0',m.roadPaint);
      mesh.flat(midX+.10,c.z2+1.08,road.x2-.16,c.z2+1.45,line,'#e3e1d0',m.roadPaint);
    }
  }
}

function signage(mesh,layout,semantic) {
  const posts=layout.posts;
  for (const [postIdx,post] of posts.entries()) {
    const {x,z,crossing}=post;
    const y=layout.surfaceAt(x,z);
    const c=layout.crossings.find(item=>item.id===crossing);
    const type=c.mode;
    const road=layout.roads?.find(r=>r.id===c.road);
    mesh.semantic=semantic?label.pole:0;
    // Stepped cast-iron plinth + galvanized steel pole
    mesh.cylinder(x,z,y,.14,.14,.12,'#343a3d',10,m.metal);
    const poleH=(type==='signal'&&!layout.authored)?4.75:2.72;
    mesh.cylinder(x,z,y+.12,poleH-.12,.075,.058,'#484f52',10,m.metal);
    const colors={signal:'#222a2b',guard:'#b5933c',stop:'#b93f31',yield:'#d43d2d'};
    mesh.semantic=semantic?(type==='stop'||type==='yield'?label.sign:label.signal):0;
    if (type==='stop') {
      const horizRoad=road&&road.axis==='h'&&!layout.authored;
      if (horizRoad) {
        mesh.tube([x-.048,y+2.23,z],[x+.048,y+2.23,z],.285,.285,'#e9e4d2',8,m.enamel);
        mesh.tube([x-.052,y+2.23,z],[x+.052,y+2.23,z],.255,.255,colors[type],8,m.emitter);
        mesh.block(x-.058,y+2.20,z-.13,x+.058,y+2.26,z+.13,'#f4e9ce',m.emitter);
      } else {
        mesh.tube([x,y+2.23,z-.048],[x,y+2.23,z+.048],.285,.285,'#e9e4d2',8,m.enamel);
        mesh.tube([x,y+2.23,z-.052],[x,y+2.23,z+.052],.255,.255,colors[type],8,m.emitter);
        if (!layout.authored) {
          mesh.block(x-.13,y+2.20,z-.058,x+.13,y+2.26,z+.058,'#f4e9ce',m.emitter);
        } else {
          const glyphs=[
            [[0,0,3],[0,1,1],[0,2,3],[2,3,3],[0,4,3]],
            [[0,0,3],[1,1,2],[1,2,2],[1,3,2],[1,4,2]],
            [[0,0,3],[0,1,1],[2,1,3],[0,2,1],[2,2,3],[0,3,1],[2,3,3],[0,4,3]],
            [[0,0,3],[0,1,1],[2,1,3],[0,2,3],[0,3,1],[0,4,1]],
          ];
          for (const [i,glyph] of glyphs.entries()) for (const [a,row,b] of glyph) {
            const start=x-.166+i*.085,base=y+2.285-row*.024;
            mesh.block(start+a*.020,base,z-.056,start+b*.020,base+.018,z+.056,'#f4e9ce',m.roadPaint);
          }
        }
      }
    } else if (type==='yield') {
      // Inverted triangular red-bordered white YIELD sign facing oncoming road traffic
      const yc=y+2.25;
      const horizRoad=road&&road.axis==='h'&&!layout.authored;
      if (horizRoad) {
        for (const dx of [-.048,.048]) {
          mesh.triangle([x+dx,yc+.22,z-.28],[x+dx,yc+.22,z+.28],[x+dx,yc-.26,z],'#d43d2d',1,m.enamel);
          mesh.triangle([x+dx*1.12,yc+.16,z-.19],[x+dx*1.12,yc+.16,z+.19],[x+dx*1.12,yc-.15,z],'#f2eee0',1,m.enamel);
        }
      } else {
        for (const dz of [-.048,.048]) {
          mesh.triangle([x-.28,yc+.22,z+dz],[x+.28,yc+.22,z+dz],[x,yc-.26,z+dz],'#d43d2d',1,m.enamel);
          mesh.triangle([x-.19,yc+.16,z+dz*1.12],[x+.19,yc+.16,z+dz*1.12],[x,yc-.15,z+dz*1.12],'#f2eee0',1,m.enamel);
        }
      }
      mesh.block(x-.05,y+2.05,z-.05,x+.05,y+2.42,z+.05,'#484f52',m.metal);
    } else {
      // Pedestrian push-button post box at 1.15m height
      mesh.block(x-.09,y+1.06,z-.09,x+.09,y+1.30,z+.09,'#d4ad3e',m.enamel);
      mesh.block(x-.03,y+1.14,z-.105,x+.03,y+1.20,z+.105,'#c8cfd1',m.metal);
      // Visored pedestrian signal head housing (keeps lens coords redY=2.505, greenY=2.285, face=0.153)
      mesh.block(x-.15,y+2.10,z-.15,x+.15,y+2.64,z+.15,colors[type],m.metal);
      // Projecting sun visors above red & green lenses on all 4 sides
      for (const vy of [2.575,2.355]) {
        mesh.block(x-.24,y+vy,z-.10,x+.24,y+vy+.024,z+.10,'#1b2022',m.metal);
        mesh.block(x-.10,y+vy,z-.24,x+.10,y+vy+.024,z+.24,'#1b2022',m.metal);
      }
      // Small street-name blade plate near top of pedestrian pole
      mesh.block(x-.34,y+2.74,z-.03,x+.34,y+2.90,z+.03,'#1f4d3b',m.enamel);
      // Cantilevered overhead traffic-signal mast arm extending over the road (for signal crossings)
      if (type==='signal'&&road&&!layout.authored&&postIdx%2===0) {
        const horiz=road.axis==='h';
        const dir=horiz?(z<road.center?1:-1):(x<road.center?1:-1);
        const armLen=Math.min(3.0,road.width*.46);
        const ay=y+4.65;
        const tip=horiz?[x,ay,z+dir*armLen]:[x+dir*armLen,ay,z];
        mesh.semantic=semantic?label.pole:0;
        mesh.tube([x,ay,z],tip,.052,.038,'#484f52',8,m.metal);
        mesh.tube([x,ay-.55,z],horiz?[x,ay-.04,z+dir*armLen*.45]:[x+dir*armLen*.45,ay-.04,z],.024,.020,'#484f52',6,m.metal);
        // Suspended 3-aspect overhead vehicle traffic light housing with visors
        mesh.semantic=semantic?label.signal:0;
        const hx=horiz?x:x+dir*(armLen-.45), hz=horiz?z+dir*(armLen-.45):z;
        mesh.block(hx-.16,ay-.64,hz-.16,hx+.16,ay-.04,hz+.16,'#1e2426',m.metal);
        for (const [ly,lcol] of [[ay-.16,'#d42c1c'],[ay-.34,'#e09e24'],[ay-.52,'#1fb85a']]) {
          mesh.block(hx-.21,ly+.055,hz-.09,hx+.21,ly+.075,hz+.09,'#141819',m.metal);
          mesh.block(hx-.09,ly+.055,hz-.21,hx+.09,ly+.075,hz+.21,'#141819',m.metal);
          mesh.block(hx-.168,ly-.045,hz-.055,hx+.168,ly+.045,hz+.055,lcol,m.emitter);
          mesh.block(hx-.055,ly-.045,hz-.168,hx+.055,ly+.045,hz+.168,lcol,m.emitter);
        }
      }
    }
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
  for (const plaza of layout.plazas??[]) {
    const pMat=streetKit&&plaza.surface==='brick'?m.streetBrick:plaza.surface==='stone'?m.concrete:m.paving;
    const pCol=plaza.surface==='brick'?'#b99a82':plaza.surface==='stone'?'#b4b2a9':'#beb9ab';
    paint(mesh,plaza,-.0032,pCol,pMat);
    // Subtle flush granite border framing pocket plaza
    const b=.24;
    mesh.flat(plaza.x1,plaza.z1,plaza.x2,plaza.z1+b,-.0026,'#9b988e',m.concrete);
    mesh.flat(plaza.x1,plaza.z2-b,plaza.x2,plaza.z2,-.0026,'#9b988e',m.concrete);
    mesh.flat(plaza.x1,plaza.z1,plaza.x1+b,plaza.z2,-.0026,'#9b988e',m.concrete);
    mesh.flat(plaza.x2-b,plaza.z1,plaza.x2,plaza.z2,-.0026,'#9b988e',m.concrete);
  }
  for (const zone of layout.zones) {
    const zCol=zone.kind==='cafe'||zone.kind==='plaza'?'#b8a088':zone.kind==='school'?'#b5a888':'#ab9980';
    const zMat=streetKit&&(zone.kind==='cafe'||zone.kind==='plaza')?m.streetBrick:m.paving;
    paint(mesh,zone,-.002,zCol,zMat);
  }
  mark(label.road);
  for (const road of roads) street(mesh,road,roads,groundedMarkings);
  for (const c of layout.crossings) crossingPaint(mesh,c,roads.find(r=>r.id===c.road),groundedMarkings);
  for (const med of layout.medians??[]) {
    const h=med.island?.065:.095;
    mesh.block(med.x1,-.01,med.z1,med.x2,h,med.z2,'#9f9d94',m.concrete);
    mesh.flat(med.x1+.10,med.z1+.10,med.x2-.10,med.z2-.10,h+.002,med.island?'#c8c4b6':'#627556',
      med.island?m.paving:m.grass);
    // Crisp high-visibility yellow curb-nose warning stripes on median ends
    const horiz=med.axis==='h';
    if (horiz) {
      mesh.block(med.x1-.01,0,med.z1-.01,med.x1+.28,h+.005,med.z2+.01,'#dfb540',m.roadPaint);
      mesh.block(med.x2-.28,0,med.z1-.01,med.x2+.01,h+.005,med.z2+.01,'#dfb540',m.roadPaint);
    } else {
      mesh.block(med.x1-.01,0,med.z1-.01,med.x2+.01,h+.005,med.z1+.28,'#dfb540',m.roadPaint);
      mesh.block(med.x1-.01,0,med.z2-.28,med.x2+.01,h+.005,med.z2+.01,'#dfb540',m.roadPaint);
    }
  }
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
  const instancedProps=new Set(['bench','planter','bin','shelter','stall','barrier','bollard',
    'cafe_table','kiosk','bike_rack','cone','utility_box','container','parked_van']);
  for (const item of [...layout.props,...layout.barriers]) {
    if (streetKit&&instancedProps.has(item.kind)) continue;
    mark(item.kind==='barrier'?label.fence:item.kind==='stall'||item.kind==='shelter'||item.kind==='kiosk'?label.building:label.wall);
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
