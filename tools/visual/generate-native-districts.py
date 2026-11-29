"""Build distinct districts on the verified pedestrian graph of a CARLA town."""
import argparse
from collections import defaultdict
import heapq
import json
import math
from pathlib import Path
import random

from native_navmesh import inside


TOWN10 = [
    ('西南信控街口', (-122, -78, 7, -12)),
    ('西侧沿街步道', (-123, -28, -23, 86)),
    ('东侧支路街区', (19, -58, 120, 72)),
    ('北侧横道街坊', (-108, 35, 55, 147)),
]


def district_routes(data, bounds, seed, count=20):
    west, south, east, north = bounds
    points = [(n['x'], n['z']) for n in data['nodes']]

    def in_district(p):
        return west <= p[0] <= east and south <= p[1] <= north

    links = defaultdict(list)
    for edge in data['edges']:
        a, b, portal = edge['from'], edge['to'], edge['portal']
        if in_district(points[a]) and in_district(points[b]) and in_district(portal):
            links[a].append((b, edge))
            links[b].append((a, edge))

    cells = defaultdict(list)
    for poly in data['navmesh']:
        if poly['area'] not in (1, 2, 4, 63):
            continue
        for x in range(math.floor(poly['x1']/4), math.floor(poly['x2']/4)+1):
            for z in range(math.floor(poly['z1']/4), math.floor(poly['z2']/4)+1):
                cells[x, z].append(poly)
    offsets = [(0, 0)] + [(.36*math.cos(i*math.pi/4), .36*math.sin(i*math.pi/4)) for i in range(8)]

    def on_walkway(x, z):
        return any(inside(poly['polygon'], x, z) for poly in cells.get((math.floor(x/4), math.floor(z/4)), ()))

    max_step=data.get('routeHeightStep')

    def height(x, z):
        poly=next((p for p in cells.get((math.floor(x/4),math.floor(z/4)), ())
                   if inside(p['polygon'],x,z)),None)
        if poly is None:
            return None
        a,b,c=poly['vertices'][:3]
        denom=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(denom)<1e-9:
            return poly['y']
        u=((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(z-c[1]))/denom
        v=((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(z-c[1]))/denom
        return u*a[2]+v*b[2]+(1-u-v)*c[2]

    def clear(a, b):
        samples = max(1, math.ceil(math.dist(a, b)/.15))
        last_y=None
        for i in range(samples+1):
            x = a[0] + (b[0]-a[0])*i/samples
            z = a[1] + (b[1]-a[1])*i/samples
            if not all(on_walkway(x+dx, z+dz) for dx, dz in offsets):
                return False
            if max_step is not None:
                y=height(x,z)
                if y is None or last_y is not None and abs(y-last_y)>max_step:
                    return False
                last_y=y
        return True

    rng = random.Random(seed)
    endpoint_areas=data.get('routeEndpointAreas')
    endpoints=set(links)
    if endpoint_areas:
        endpoints={i for i in links if any(p['area'] in endpoint_areas and inside(p['polygon'],*points[i])
            for p in cells.get(tuple(math.floor(v/4) for v in points[i]),()))}
    starts = [i for i in links if i in endpoints]
    rng.shuffle(starts)
    candidates = []
    for start in starts[:200]:
        costs, parents, queue = {start: 0}, {}, [(0, start)]
        while queue:
            cost, at = heapq.heappop(queue)
            if cost != costs[at] or cost > 104:
                continue
            for other, edge in links[at]:
                total = cost + edge['cost']
                if total < costs.get(other, math.inf):
                    costs[other], parents[other] = total, (at, edge)
                    heapq.heappush(queue, (total, other))
        goals = [idx for idx, cost in costs.items() if idx in endpoints and
                 30 < cost < 105 and math.dist(points[idx], points[start]) > 22]
        if not goals:
            continue
        for end in rng.sample(goals, min(3, len(goals))):
            at, raw, crossings = end, [points[end]], []
            while at != start:
                at, edge = parents[at]
                raw.extend((edge['portal'], points[at]))
                if edge['crossing'] and edge['crossing'] not in crossings:
                    crossings.append(edge['crossing'])
            candidates.append((start, end, raw[::-1], crossings[::-1]))

    modes = {crossing['id']: crossing['mode'] for crossing in data['crossings']}
    selected = []
    occupied = set()
    # Spread starts and destinations across the district and draw routes with
    # signals, unprotected crossings and sidewalk-only paths where available.
    while len(selected)<count:
        requested = ('signal', 'yield', 'sidewalk')[len(selected) % 3]
        def rank(candidate):
            a, b, raw, crossings = candidate
            semantics = {modes[c] for c in crossings} or {'sidewalk'}
            position = tuple(math.floor(v/10) for v in (*points[a], *points[b]))
            diversity = min((math.dist(points[a], points[r['start']]) + math.dist(points[b], points[r['goal']])
                             for r in selected), default=0)
            return (requested in semantics, position not in occupied, diversity)

        if not candidates:
            raise ValueError(f'District {bounds} has only {len(selected)} connected routes')
        best = max(candidates, key=rank)
        candidates.remove(best)
        start, end, raw, _ = best
        shortened, at = [raw[0]], 0
        while at < len(raw)-1:
            far = min(at+24, len(raw)-1)
            while far > at+1 and not clear(raw[at], raw[far]):
                far -= 1
            shortened.append(raw[far])
            at = far
        if max_step is not None and not all(clear(a,b) for a,b in zip(shortened,shortened[1:])):
            continue
        occupied.add(tuple(math.floor(v/10) for v in (*points[start], *points[end])))
        crossed = []
        for a, b in zip(shortened, shortened[1:]):
            samples = max(1, math.ceil(math.dist(a, b)/.15))
            for i in range(samples+1):
                x = a[0] + (b[0]-a[0])*i/samples
                z = a[1] + (b[1]-a[1])*i/samples
                for c in data['crossings']:
                    if (c['id'] not in crossed and c['x1']<=x<=c['x2'] and c['z1']<=z<=c['z2'] and
                            any(inside(p,x,z) for p in c.get('polygons',[c['polygon']]))):
                        crossed.append(c['id'])
        selected.append({'start':start, 'goal':end, 'points':shortened, 'crossings':crossed,
                         'length':sum(math.dist(a,b) for a,b in zip(shortened, shortened[1:]))})
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--map-file', type=Path, default=Path('.eden/carla/map.json'))
    parser.add_argument('--output', type=Path, default=Path('src/native-district-routes.mjs'))
    parser.add_argument('--district', action='append', nargs=5, metavar=('NAME','X1','Z1','X2','Z2'))
    args = parser.parse_args()
    data = json.loads(args.map_file.read_text())
    specs = [(name, tuple(map(float, bounds))) for name, *bounds in args.district] if args.district else TOWN10
    districts = []
    for i, (name, bounds) in enumerate(specs):
        routes = district_routes(data, bounds, seed=54317+i*6271)
        districts.append({'name':name, 'nativeMap':data['nativeMap'], 'bounds':bounds, 'routes':routes})
        print(json.dumps({'district':name, 'routes':len(routes), 'lengths':[round(r['length']) for r in routes]},ensure_ascii=False),flush=True)
    args.output.write_text('// Generated by tools/visual/generate-native-districts.py.\nexport default '+
                           json.dumps(districts, ensure_ascii=False, separators=(',', ':'))+';\n',encoding='utf-8')


if __name__ == '__main__':
    main()
