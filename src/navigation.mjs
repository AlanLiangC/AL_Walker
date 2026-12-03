import { clamp, contains, distance, heading, randomSource, wrap } from './math.mjs';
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

function perpDistance(pt, a, b) {
  const dx = b[0] - a[0], dz = b[1] - a[1];
  const len = Math.hypot(dx, dz);
  if (len < 1e-6) return distance(pt, a);
  return Math.abs(dx * (a[1] - pt[1]) - (a[0] - pt[0]) * dz) / len;
}

function douglasPeucker(points, epsilon) {
  if (points.length <= 2) return points.map(p => p.slice());
  let maxDist = -1, index = 0;
  for (let i = 1; i < points.length - 1; i++) {
    const d = perpDistance(points[i], points[0], points.at(-1));
    if (d > maxDist) { maxDist = d; index = i; }
  }
  if (maxDist > epsilon) {
    const left = douglasPeucker(points.slice(0, index + 1), epsilon);
    const right = douglasPeucker(points.slice(index), epsilon);
    return [...left.slice(0, -1), ...right];
  }
  return [points[0].slice(), points.at(-1).slice()];
}

export function evalTrackFromGuidance(guidanceLevel = 'precise') {
  if (guidanceLevel === 'waypoint-only' || guidanceLevel === 'track-a') return 'track-a';
  if (guidanceLevel === 'coarse' || guidanceLevel === 'track-b') return 'track-b';
  return 'track-c';
}

export function guidanceFromEvalTrack(evalTrack = 'track-c') {
  if (evalTrack === 'track-a' || evalTrack === 'waypoint-only') return 'waypoint-only';
  if (evalTrack === 'track-b' || evalTrack === 'coarse') return 'coarse';
  return 'precise';
}

function insideAnyRoad(x, z, layoutRoads = [], pad = 0.55) {
  for (const r of layoutRoads) {
    if (r.x1 != null && r.x2 != null && r.z1 != null && r.z2 != null) {
      if (x >= r.x1 - pad && x <= r.x2 + pad && z >= r.z1 - pad && z <= r.z2 + pad) return true;
    } else if (r.axis === 'h' && r.center != null) {
      const half = (r.width ?? 6.4) * 0.5 + pad;
      if (Math.abs(z - r.center) <= half) return true;
    } else if (r.axis === 'v' && r.center != null) {
      const half = (r.width ?? 6.4) * 0.5 + pad;
      if (Math.abs(x - r.center) <= half) return true;
    }
  }
  return false;
}

/**
 * Extract sparse LEGAL sidewalk corner / landmark waypoints spaced ~22-45m apart
 * for Track A (Macro Point-Goal) and real-robot deployment (OSM / Amap corner nodes).
 * Strictly NEVER places waypoints inside motor-vehicle roadways!
 */
export function extractLegalMacroWaypoints(
  points,
  layoutRoads = [],
  { minSpacingM = 22.0, cornerMinSpacingM = 14.0, seed = 1, jitterM = 0.30 } = {},
) {
  if (!points || points.length < 2) return (points ?? []).map(p => p.slice());
  const rand = randomSource((seed ^ 0x2c9e57) >>> 0);
  const start = points[0].slice();
  const goal = points.at(-1).slice();
  const simplified = douglasPeucker(points, 3.2);
  const kept = [start];

  for (let i = 1; i < simplified.length - 1; i++) {
    const prev = kept.at(-1);
    const cur = simplified[i];
    const next = simplified[i + 1];
    const dPrev = distance(prev, cur);
    const dGoal = distance(cur, goal);
    if (dGoal < cornerMinSpacingM) continue;
    const turn = Math.abs(wrap(heading(cur, next) - heading(prev, cur)));
    const isSharpCorner = turn > 0.62;
    const reqDist = isSharpCorner ? cornerMinSpacingM : minSpacingM;
    if (dPrev < reqDist) continue;

    // Optional tiny real-world consumer GPS/OSM jitter strictly verified OUTSIDE every road box
    let [x, z] = cur;
    if (jitterM > 0 && !insideAnyRoad(x, z, layoutRoads, 0.3)) {
      const ang = rand() * Math.PI * 2;
      const rad = rand() * jitterM;
      const cx = x + Math.cos(ang) * rad;
      const cz = z + Math.sin(ang) * rad;
      if (!insideAnyRoad(cx, cz, layoutRoads, 0.55)) {
        x = cx;
        z = cz;
      }
    }
    kept.push([Number(x.toFixed(2)), Number(z.toFixed(2))]);
  }
  kept.push([Number(goal[0].toFixed(2)), Number(goal[1].toFixed(2))]);
  return kept;
}

/**
 * Convert a ground-truth sidewalk/crosswalk route into the protocol-specific policy route:
 * - Track C (`precise`): exact sidewalk & crosswalk reference polyline (1.8 m).
 * - Track A (`waypoint-only` / Macro Point-Goal): sparse LEGAL sidewalk corner waypoints
 *   (22-45 m apart), NEVER placing illegal anchors inside vehicle lanes!
 * - Track B (`coarse` / Map-Conditioned BEV Corridor): realistic mobile-map street-level
 *   corridor (6.5 m) pulled toward street centerlines & desnapped from zebra paint, paired
 *   with a public static BEV map and natural turn-by-turn guidance.
 */
export function degradeRoute(points, guidanceLevel = 'precise', seed = 1, routeCrossings = [], layoutRoads = []) {
  if (!points || points.length < 2 || guidanceLevel === 'precise') {
    return points.map(p => p.slice());
  }
  if (guidanceLevel === 'waypoint-only') {
    return extractLegalMacroWaypoints(points, layoutRoads, {
      minSpacingM: 22.0,
      cornerMinSpacingM: 14.0,
      seed,
      jitterM: 0.30,
    });
  }
  const rand = randomSource((seed ^ 0x51a7c3) >>> 0);
  const start = points[0].slice();
  const goal = points.at(-1).slice();

  // Track B (`coarse`): macro street topology corridor (Amap / Google Maps blue walking ribbon)
  const simplified = douglasPeucker(points, 2.6);
  const minHop = 12.0;
  const macro = [simplified[0]];
  for (let i = 1; i < simplified.length - 1; i++) {
    if (distance(macro.at(-1), simplified[i]) >= minHop && distance(simplified[i], goal) >= minHop * 0.7) {
      macro.push(simplified[i]);
    }
  }
  macro.push(goal);

  const globalSign = rand() < 0.5 ? -1 : 1;
  const result = [start];
  for (let i = 1; i < macro.length - 1; i++) {
    let [x, z] = macro[i];
    let shifted = false;

    for (const r of layoutRoads) {
      if (r.axis === 'h' && Math.abs(z - r.center) < (r.width ?? 6.4) * 0.5 + 4.5) {
        z = z + (r.center - z) * 0.65;
        if (routeCrossings.some(c => c.road === r.id && Math.abs(x - (c.x1 + c.x2) * 0.5) < 4.5)) {
          x += globalSign * (2.6 + rand() * 1.8);
        }
        shifted = true;
        break;
      }
      if (r.axis === 'v' && Math.abs(x - r.center) < (r.width ?? 6.4) * 0.5 + 4.5) {
        x = x + (r.center - x) * 0.65;
        if (routeCrossings.some(c => c.road === r.id && Math.abs(z - (c.z1 + c.z2) * 0.5) < 4.5)) {
          z += globalSign * (2.6 + rand() * 1.8);
        }
        shifted = true;
        break;
      }
    }

    if (!shifted) {
      const prev = macro[i - 1], next = macro[i + 1];
      const dx = next[0] - prev[0], dz = next[1] - prev[1];
      const len = Math.hypot(dx, dz) || 1;
      const nx = -dz / len, nz = dx / len;
      const mag = 1.6 + rand() * 1.1;
      x += nx * globalSign * mag;
      z += nz * globalSign * mag;
    }
    result.push([Number(x.toFixed(2)), Number(z.toFixed(2))]);
  }
  result.push(goal);
  return result;
}

/**
 * Produce concise, human-like street-level navigation guidance for Track A / B / C.
 */
export function buildNaturalGuidance(policyPoints, guidanceLevel = 'precise', routeCrossings = []) {
  if (!policyPoints || policyPoints.length < 2) return null;
  const segs = [];
  for (let i = 1; i < policyPoints.length; i++) {
    const a = policyPoints[i - 1], b = policyPoints[i];
    const len = distance(a, b);
    if (len < 1.0) continue;
    const yaw = heading(a, b);
    if (segs.length && Math.abs(wrap(yaw - segs.at(-1).yaw)) < 0.42) {
      segs.at(-1).len += len;
      segs.at(-1).yaw = heading(segs.at(-1).from, b);
    } else {
      segs.push({ from: a, len, yaw });
    }
  }
  if (!segs.length) return null;
  const round5 = m => Math.max(5, Math.round(m / 5) * 5);
  const parts = [`沿前方街区直行约 ${round5(segs[0].len)} 米`];
  for (let i = 1; i < segs.length; i++) {
    const turn = wrap(segs[i].yaw - segs[i - 1].yaw);
    if (Math.abs(turn) > 0.42) {
      parts.push(turn > 0 ? '在路口右转' : '在路口左转');
    }
    parts.push(`继续沿街前行约 ${round5(segs[i].len)} 米`);
  }
  const track = evalTrackFromGuidance(guidanceLevel);
  const suffix = track === 'track-c'
    ? '到达目的地（Track C · 精确参考路线社交合规评测）'
    : track === 'track-a'
      ? `到达目的地（Track A · 仅给路口级合法稀疏航点，${routeCrossings.length ? '请自主在人行道与斑马线通行并遵守信号，' : ''}局部选道与避障完全自主决策）`
      : `到达目的地（Track B · 公开街区 BEV 走廊图引导，${routeCrossings.length ? '请结合地图与局部视野寻找斑马线并遵守信号，' : ''}自主选择安全人行道通行）`;
  return parts.join('，') + '，' + suffix;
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
