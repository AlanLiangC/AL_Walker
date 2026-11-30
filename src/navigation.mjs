import { clamp, contains, distance, heading, wrap } from './math.mjs';
import { crossings, crossingSignal } from './city.mjs';

export function makeRoute(points) {
  let total = 0;
  const segments = points.slice(1).map((to, index) => {
    const from = points[index];
    const length = distance(from, to);
    const segment = { from, to, length, start:total, yaw:heading(from, to) };
    total += length;
    return segment;
  });
  const turns = segments.flatMap((segment, index) => {
    if (index === 0) return [];
    const angle = wrap(segment.yaw - segments[index - 1].yaw);
    return Math.abs(angle) > .35 ? [{ index, along:segment.start, angle }] : [];
  });
  return { points, segments, total, turns };
}

export function locate(route, x, z, {from=0,to=route.total}={}) {
  let best = { offset:Infinity };
  for (const [index, segment] of route.segments.entries()) {
    const [a, b] = segment.from;
    const [c, d] = segment.to;
    if (!segment.length || segment.start>to || segment.start+segment.length<from) continue;
    const fraction = clamp(((x-a)*(c-a)+(z-b)*(d-b)) / segment.length**2,
      Math.max(0,(from-segment.start)/segment.length), Math.min(1,(to-segment.start)/segment.length));
    const offset = Math.hypot(x-a-(c-a)*fraction, z-b-(d-b)*fraction);
    if (offset <= best.offset) {
      best = { index, offset, along:segment.start + fraction*segment.length };
    }
  }
  return best;
}

const routeCrossings = new WeakMap();
const cross = (ax, az, bx, bz) => ax * bz - az * bx;

function intersectionSpans(segment, crossing, polygons) {
  const [x, z] = segment.from, [u, v] = segment.to;
  if (Math.max(x,u) < crossing.x1 || Math.min(x,u) > crossing.x2 ||
      Math.max(z,v) < crossing.z1 || Math.min(z,v) > crossing.z2) return [];
  const fractions = [0,1];
  for (const polygon of polygons) for (let i = 0; i < polygon.length; i++) {
    const [a,b] = polygon[i], [c,d] = polygon[(i+1) % polygon.length];
    const determinant = cross(u-x,v-z,c-a,d-b);
    if (Math.abs(determinant) < 1e-9) continue;
    const along = cross(a-x,b-z,c-a,d-b) / determinant;
    const edge = cross(a-x,b-z,u-x,v-z) / determinant;
    if (along >= 0 && along <= 1 && edge >= 0 && edge <= 1) fractions.push(along);
  }
  fractions.sort((a,b) => a-b);
  return fractions.slice(1).flatMap((last,i) => {
    const first = fractions[i], middle = (first+last)/2;
    return last-first > 1e-6 && contains(crossing,x+(u-x)*middle,z+(v-z)*middle)
      ? [[segment.start+first*segment.length,segment.start+last*segment.length]] : [];
  });
}

export function crossingsOnRoute(route, intersections) {
  let cache = routeCrossings.get(route);
  if (!cache) routeCrossings.set(route, cache = new WeakMap());
  if (cache.has(intersections)) return cache.get(intersections);
  const passages = intersections.flatMap(crossing => {
    const { x1, x2, z1, z2 } = crossing;
    const polygons = crossing.polygons ?? [crossing.polygon ?? [[x1,z1],[x2,z1],[x2,z2],[x1,z2]]];
    const spans = [];
    for (const segment of route.segments) for (const [entry,exit] of intersectionSpans(segment,crossing,polygons)) {
      const previous = spans.at(-1);
      if (previous && entry <= previous.exit + .001) previous.exit = exit;
      else spans.push({ crossing, entry, exit });
    }
    return spans;
  }).sort((a,b) => a.entry-b.entry);
  cache.set(intersections, passages);
  return passages;
}

export function guidance(route, player, time, intersections = crossings, signalAt = crossingSignal, leg) {
  const nearest = locate(route, player.x, player.z, leg);
  const active = route.segments[nearest.index];
  const remaining = Math.max(route.total - nearest.along + (leg?nearest.offset:0),
    distance([player.x,player.z], route.points.at(-1)));
  const upcomingTurns = route.turns.filter(turn => turn.index > nearest.index);
  const next = upcomingTurns[0];
  const upcomingCrossings = crossingsOnRoute(route, intersections).filter(item => item.exit > nearest.along);
  const upcomingCrossing = upcomingCrossings[0];
  let instruction = '沿路线直行';
  let symbol = '↑';
  let maneuverDistance = next ? Math.max(0, next.along-nearest.along) : remaining;
  if (next && maneuverDistance <= 30) {
    const turn = next.angle;
    if (Math.abs(turn) > 1.9) [instruction, symbol] = turn > 0 ? ['前方急右转','↱'] : ['前方急左转','↰'];
    else [instruction, symbol] = turn > 0 ? ['前方右转','↱'] : ['前方左转','↰'];
  }
  if (remaining < 5) [instruction, symbol] = ['即将抵达','◎'];
  if (Math.abs(wrap(active.yaw-player.yaw)) > 2.25 && remaining > 5) {
    [instruction, symbol] = ['请调转方向','↶'];
  }
  if (nearest.offset > 6) {
    [instruction, symbol] = ['已偏离路线','↺'];
    maneuverDistance = nearest.offset;
  }
  return {
    ...nearest, remaining, instruction, symbol, maneuverDistance,
    turnsRemaining: upcomingTurns.length,
    crossingsRemaining: upcomingCrossings.length,
    etaSeconds:Math.ceil(remaining / 1.25),
    signal:upcomingCrossing && upcomingCrossing.entry-nearest.along <= 28 ? {
      id:upcomingCrossing.crossing.id, name:upcomingCrossing.crossing.name,
      speed:upcomingCrossing.crossing.speed,
      distance:Math.max(0,upcomingCrossing.entry-nearest.along),
      ...signalAt(time, upcomingCrossing.crossing),
    } : null,
  };
}
