import { nativeMapFor } from './native-maps.mjs';
import { areaDistance, contains, distance, intersects } from './math.mjs';

function index(areas,cell=8,margin=0) {
  const bins=new Map();
  for(const area of areas)for(let x=Math.floor((area.x1-margin)/cell);x<=Math.floor((area.x2+margin)/cell);x++)
    for(let z=Math.floor((area.z1-margin)/cell);z<=Math.floor((area.z2+margin)/cell);z++) {
      const key=x+','+z;if(!bins.has(key))bins.set(key,[]);bins.get(key).push(area);
    }
  return (x,z)=>bins.get(Math.floor(x/cell)+','+Math.floor(z/cell))??[];
}

export function nativeStreet(scene,family,variant,district) {
  const data=nativeMapFor(district?.nativeMap);
  if(!data)throw Error('原生城市尚未准备完成');
  const walkIndex=index(data.walkways),roadIndex=index(data.roadStrips),objects=index(data.colliders);
  // Exported tile vertices are rounded to 0.1 mm. Treat shared tile edges as continuous.
  const seam=data.walkways.length ? 0 : .0002;
  const navIndex=data.navmesh?index(data.navmesh,8,seam):null;
  const paved=(x,z)=>navIndex?navIndex(x,z).some(a=>contains(a,x,z)||seam>0&&areaDistance(a,x,z)<=seam):
    walkIndex(x,z).some(a=>contains(a,x,z))||roadIndex(x,z).some(a=>contains(a,x,z))||
    data.crossings.some(a=>contains(a,x,z));
  const surfaceAt=(x,z)=>{
    if(navIndex) {
      const nearby=navIndex(x,z);
      const nav=(seam?nearby.find(p=>p.area!==3&&contains(p,x,z)):undefined)??
        nearby.find(p=>areaDistance(p,x,z)<.001);
      if(nav) {
        const [a,b,c]=nav.vertices;
        const denominator=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1]);
        if(Math.abs(denominator)<1e-9)return nav.y;
        const u=((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(z-c[1]))/denominator;
        const v=((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(z-c[1]))/denominator;
        return u*a[2]+v*b[2]+(1-u-v)*c[2];
      }
    }
    const near=[...walkIndex(x,z),...roadIndex(x,z)];
    const area=near.find(a=>contains(a,x,z))??near.sort((a,b)=>areaDistance(a,x,z)-areaDistance(b,x,z))[0];
    if(!area)return 0;
    const [a,b]=[area.a,area.b],dx=b[0]-a[0],dz=b[1]-a[1];
    const t=Math.max(0,Math.min(1,((x-a[0])*dx+(z-a[1])*dz)/(dx*dx+dz*dz)));
    return a[2]+(b[2]-a[2])*t;
  };
  const traversable=(x,z,r=0)=>{
    const extra=navIndex?Math.max(0,r-(data.navmeshAgentRadius??.3)):r;
    return [[x,z],[x-extra,z],[x+extra,z],[x,z-extra],[x,z+extra]].every(([a,b])=>paved(a,b))&&
      (!!navIndex||!objects(x,z).some(o=>o.y<surfaceAt(x,z)+.65&&intersects(o,x,z,r)));
  };
  const roads=[{...data.bounds,id:'native-road',name:'原生城市道路'}];
  const crossings=data.crossings.map(c=>({...c}));
  const edges=data.edges.map(e=>({...e,crossing:e.crossing?crossings.find(c=>c.id===e.crossing):null}));
  const bounds=district?Object.fromEntries(['x1','z1','x2','z2'].map((key,i)=>[key,district.bounds[i]+(i<2?-5:5)])):data.bounds;
  return {...scene,family,variant,bounds,nodes:data.nodes,edges,crossings,
    colliders:data.colliders.filter(o=>o.height>.2).map(o=>({...o,...(navIndex?{solid:false}:{})})),native:data,district,designVersion:data.version,
    surfaceAt,traversable,paved,roads,roadAt:(x,z)=>{
      if(navIndex) {
        const areas=navIndex(x,z).filter(a=>areaDistance(a,x,z)<.001);
        if(areas.some(a=>[1,4,63].includes(a.area)))return undefined;
        return areas.some(a=>[2,3].includes(a.area))?roads[0]:undefined;
      }
      return roadIndex(x,z).some(a=>contains(a,x,z))?roads[0]:undefined;
    },
    profiles:['ideal','outdoor','wet','night','storm','fog','storm-night'],
    routes:district?.routes??data.routes,posts:[],lamps:[],buildings:data.colliders.filter(o=>o.kind==='building'),trees:[],props:[],
    water:[],cycleLanes:[],barriers:[],restricted:[],zones:[],facilityName:'原生城市街区'};
}
