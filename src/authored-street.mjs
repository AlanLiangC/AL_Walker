import ground from './bistro-ground.mjs';
import { box } from './city.mjs';
import { areaDistance, contains, distance, intersects, lerp } from './math.mjs';

const [xOrigin,zOrigin]=ground.origin;
const [columns,rows]=ground.size;
const cell=ground.step;
const decode=data=>Uint8Array.from(atob(data),character=>character.charCodeAt(0));
const heights=decode(ground.heights);
const surface=decode(ground.surfaces);
const bounds=box(xOrigin,zOrigin,xOrigin+(columns-1)*cell,zOrigin+(rows-1)*cell);
const sample=(x,z)=>x>=0&&x<columns&&z>=0&&z<rows ? heights[z*columns+x] : 0;
const height=(x,z)=>{
  const u=(x-xOrigin)/cell,v=(z-zOrigin)/cell,i=Math.floor(u),j=Math.floor(v);
  const samples=[sample(i,j),sample(i+1,j),sample(i,j+1),sample(i+1,j+1)];
  if (samples.some(n=>!n)) {
    const nearest=sample(Math.round(u),Math.round(v));
    return (nearest||samples.find(n=>n)||80)/ground.elevationScale;
  }
  return lerp(lerp(samples[0],samples[1],u-i),lerp(samples[2],samples[3],u-i),v-j)/ground.elevationScale;
};
const traversable=(x,z,r=0)=>[[x,z],[x-r,z],[x+r,z],[x,z-r],[x,z+r]]
  .every(([a,b])=>sample(Math.round((a-xOrigin)/cell),Math.round((b-zOrigin)/cell))>0);

const carriageway=[[16,-47],[11,-37],[5,-29],[-1,-22],[-7.6,-15],[-12.7,-8],
  [-14.1,-3.7],[-14.1,.3],[-12.8,4.1],[-9.6,8],[-4.7,11.7],[1.4,14.5],
  [11.8,18.3],[22.2,22.2],[33.8,26.6],[48,31.9],[56,36.0]];

const sidewalks=[
  [[-18.1,-5.5],[-18.4,-.1],[-17.2,3.5],[-16.6,5.3],[-16.3,6.2],[-13,10.1],
    [-11.8,11.6],[-7.9,14.6],[-6.1,15.2],[-5.0,16.45],[-3.4,17],[2,18.8],[2.6,19.1],
    [8.6,21.2],[9.2,21.5],[13.7,23],[20.3,25.7],[23.9,26.9],[31.4,29.9],[32.9,30.2]],
  [[-1.6,-13],[-5.8,-10.3],[-7.9,-8.2],[-9.7,-4.3],[-10,.5],[-8.5,2.9],[-6.1,5.6]],
  [[-1,9.2],[-.1,9.5],[1.3,9.6],[2.6,10.4]],
  [[15.5,15.5],[18.5,16.4],[26.6,19.4],[32.9,21.8]],
];

function area(a,b,halfWidth,extra=0) {
  const length=distance(a,b);
  const dx=(b[0]-a[0])/length,dz=(b[1]-a[1])/length;
  const polygon=[[a[0]-dx*extra-dz*halfWidth,a[1]-dz*extra+dx*halfWidth],
    [b[0]+dx*extra-dz*halfWidth,b[1]+dz*extra+dx*halfWidth],
    [b[0]+dx*extra+dz*halfWidth,b[1]+dz*extra-dx*halfWidth],
    [a[0]-dx*extra+dz*halfWidth,a[1]-dz*extra-dx*halfWidth]];
  const x=polygon.map(p=>p[0]),z=polygon.map(p=>p[1]);
  return {...box(Math.min(...x),Math.min(...z),Math.max(...x),Math.max(...z)),polygon};
}

function postPosition(a,b,walkways,colliders,roadAt) {
  const length=distance(a,b);
  const dx=(b[0]-a[0])/length,dz=(b[1]-a[1])/length;
  const candidates=[1.52,-1.52,1.90,-1.90,2.23,-2.23].flatMap(side=>
    [-.84,-.43,.44,.78,-1.23].map(along=>[a[0]+dx*along-dz*side,a[1]+dz*along+dx*side]));
  const location=candidates.find(([x,z])=>traversable(x,z,.17)&&!roadAt(x,z)
    && walkways.every(w=>areaDistance(w,x,z)>.84)
    && !colliders.some(o=>intersects(o,x,z,.22)));
  if (!location) throw Error('街区横道缺少可放置标牌的位置');
  const [x,z]=location;
  return {x,z};
}

export function authoredStreet(scene,family,variant) {
  const road={...bounds,id:'bistro-curve',name:'餐馆街弯道',width:5.95,path:carriageway};
  const strips=carriageway.slice(1).map((point,index)=>area(carriageway[index],point,3.0,.45));
  const roadAt=(x,z)=>strips.some(section=>contains(section,x,z)) ? road : undefined;
  const colliders=ground.obstacles.map(([x1,z1,x2,z2,y,height,kind,hull],index)=>({
    x1,z1,x2,z2,y,height,kind,id:'bistro-mesh-'+index,...(hull.length?{polygon:hull}:{}),
  }));
  const nodes=[];
  const edges=[];
  const indexes=new Map();
  for (const path of sidewalks) {
    const offset=nodes.length;
    for (const [i,[x,z]] of path.entries()) {
      const index=offset+i;
      nodes.push({x,z,index});
      indexes.set(x+','+z,index);
      if (i) edges.push({from:index-1,to:index,cost:distance(path[i-1],path[i]),crossing:null});
    }
  }
  const crossings=[];
  const posts=[];
  const walkways=edges.map(({from,to})=>area([nodes[from].x,nodes[from].z],[nodes[to].x,nodes[to].z],.03));
  for (const [index,[a,b,mode,name]] of [
    [[-18.1,-5.5],[-9.7,-4.3],'signal','弯道入口信控横道'],
    [[-6.1,15.2],[-1,9.2],'yield','餐馆前无灯礼让横道'],
    [[13.7,23],[15.5,15.5],'stop','南街停牌横道'],
  ].entries()) {
    const edgeLength=distance(a,b);
    const t=.57/edgeLength;
    const c=a.map((v,i)=>lerp(v,b[i],t)),d=b.map((v,i)=>lerp(v,a[i],t));
    const crossing={...area(c,d,1.16),id:'bistro-crossing-'+index,road:road.id,mode,name,
      phase:index+3,speed:1.05,routeEndpoints:[a,b],center:c.map((v,i)=>(v+d[i])/2)};
    crossings.push(crossing);
    edges.push({from:indexes.get(a.join(',')),to:indexes.get(b.join(',')),crossing,cost:edgeLength+7});
    for (const [start,end] of [[a,b],[b,a]]) {
      const {x,z}=postPosition(start,end,walkways,colliders,roadAt);
      posts.push({x,z,crossing:crossing.id});
      colliders.push({...box(x-.073,z-.073,x+.073,z+.073),y:height(x,z),height:2.65,
        kind:'pole',id:'bistro-post-'+posts.length});
    }
  }
  const zones=[{...area(sidewalks[2][0],sidewalks[2].at(-1),1.27),name:'露台餐饮慢行区',kind:'crowd',speed:.94}];
  const lamps=[[-10,-13],[-17,-.5],[-8.1,8.3],[1.5,10.9],[13.2,15.2],[24.3,19.3]];
  return {...scene,family,variant,bounds,roads:[road],roadAt,nodes,edges,crossings,posts,lamps,colliders,
    surfaceAt:height,traversable,authored:{strips,sidewalks,cell,columns,rows,heights,surface},
    buildings:colliders.filter(c=>c.kind==='building'),trees:[],props:[],water:[],cycleLanes:[],barriers:[],
    restricted:[],zones,facilityName:'餐馆拐角与街边露台'};
}
