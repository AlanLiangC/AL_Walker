export const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
export const lerp = (a, b, t) => a + (b - a) * t;
export const radians = degrees => degrees * Math.PI / 180;
export const wrap = angle => Math.atan2(Math.sin(angle), Math.cos(angle));
export const heading = ([x, z], [nextX, nextZ]) => Math.atan2(nextX - x, z - nextZ);
export const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
export const forward = yaw => [Math.sin(yaw), -Math.cos(yaw)];
function polygonDistance(polygon, x, z) {
  let inside=false,edgeDistance=Infinity;
  for (let i=0,j=polygon.length-1;i<polygon.length;j=i++) {
    const [ax,az]=polygon[j],[bx,bz]=polygon[i];
    const dx=bx-ax,dz=bz-az;
    if ((az>z)!==(bz>z)&&x<ax+dx*(z-az)/dz) inside=!inside;
    const length=dx*dx+dz*dz;
    const progress=length?clamp(((x-ax)*dx+(z-az)*dz)/length,0,1):0;
    edgeDistance=Math.min(edgeDistance,Math.hypot(x-ax-progress*dx,z-az-progress*dz));
  }
  return inside?0:edgeDistance;
}

export const areaDistance = (area,x,z) => area.polygons?.length
  ? Math.min(...area.polygons.map(p=>polygonDistance(p,x,z))) : area.polygon
  ? polygonDistance(area.polygon,x,z)
  : Math.hypot(x-clamp(x,area.x1,area.x2),z-clamp(z,area.z1,area.z2));
export const contains = (area,x,z) => x>=area.x1&&x<=area.x2&&z>=area.z1&&z<=area.z2
  && (area.polygons?.length ? area.polygons.some(p=>polygonDistance(p,x,z)<1e-7)
    : !area.polygon||polygonDistance(area.polygon,x,z)<1e-7);
export const intersects = (area,x,z,radius) => x>area.x1-radius&&x<area.x2+radius
  && z>area.z1-radius&&z<area.z2+radius&&areaDistance(area,x,z)<radius;

export function randomSource(seed) {
  let state = Number(seed) >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}
