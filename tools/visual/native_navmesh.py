"""Read the public CARLA MSET/Detour mesh and build obstacle-aware routes.

Binary layout follows CARLA Navigation.cpp and DetourNavMesh.h. Coordinates
are metres: Recast (x, up, z) -> CityNav (x, z, y). No scene code is executed.
"""
from collections import defaultdict
import heapq
import math
from pathlib import Path
import random
import struct
from native_crossings import associate

HEADER=struct.Struct('<15i3f3f3ff')


def inside(polygon,x,z):
    signs=[]
    for a,b in zip(polygon,polygon[1:]+polygon[:1]):
        cross=(b[0]-a[0])*(z-a[1])-(b[1]-a[1])*(x-a[0])
        if abs(cross)>1e-5:signs.append(cross>0)
    return not signs or all(v==signs[0] for v in signs)


def decode(path):
    blob=Path(path).read_bytes();magic,version,count=struct.unpack_from('<iii',blob,0)
    if magic!=0x4d534554 or version!=1:raise ValueError('Unsupported CARLA navmesh format')
    offset=40;polys=[];radius=.3;tiles=[]
    for _ in range(count):
        ref,size=struct.unpack_from('<Ii',blob,offset);offset+=8
        if not ref or not size:continue
        chunk=blob[offset:offset+size];offset+=size
        h=HEADER.unpack_from(chunk)
        if h[0]!=0x444e4156:raise ValueError('Invalid Detour tile')
        radius=h[16];vertices=struct.unpack_from('<%df'%(h[7]*3),chunk,HEADER.size)
        base=HEADER.size+h[7]*12;tile=[]
        for i in range(h[6]):
            at=base+i*32;indexes=struct.unpack_from('<6H',chunk,at+4)
            neighbors=struct.unpack_from('<6H',chunk,at+16)
            n=chunk[at+30];area=chunk[at+31]&63
            if n<3:continue
            points=[[vertices[j*3],vertices[j*3+2],vertices[j*3+1]] for j in indexes[:n]]
            polygon=[p[:2] for p in points];xs,zs=zip(*polygon)
            obj={'polygon':polygon,'vertices':points,'area':area,'x1':min(xs),'x2':max(xs),'z1':min(zs),'z2':max(zs),
                'y':sum(p[2] for p in points)/n,'neighbors':neighbors[:n],'local':i,'tile':len(tiles),'id':len(polys)}
            polys.append(obj);tile.append(obj)
        tiles.append(tile)
    return polys,tiles,radius


def street_level(road_strips):
    """Reject disconnected upper and lower layers near the campus road deck."""
    roads=[a['a'] for a in road_strips]
    def allowed(poly):
        x,z=(poly['x1']+poly['x2'])/2,(poly['z1']+poly['z2'])/2
        gap,road_y=min(((x-a)**2+(z-b)**2,y) for a,b,y in roads)
        return abs(poly['y']-road_y)<=2.2+min(2.8,math.sqrt(gap)*.06)
    return allowed


def routes_from_mesh(path,crossings,region=None,level=None):
    polys,tiles,radius=decode(path)
    if region is not None:
        west,south,east,north=region
        polys=[p for p in polys if west<=.5*(p['x1']+p['x2'])<=east and south<=.5*(p['z1']+p['z2'])<=north
               and (level is None or level(p))]
        keep={p['id'] for p in polys}
        tiles=[[p for p in tile if p['id'] in keep] for tile in tiles]
    associate(polys,crossings)
    walk=[p for p in polys if p['area'] in (1,2,4,63)]
    node_for={p['id']:i for i,p in enumerate(walk)}
    nodes=[{'index':i,'x':sum(v[0] for v in p['polygon'])/len(p['polygon']),
            'z':sum(v[1] for v in p['polygon'])/len(p['polygon']),'y':p['y'],'width':1.8} for i,p in enumerate(walk)]
    links={};seams=defaultdict(list)
    def connect(a,b,ends):
        if a['id'] not in node_for or b['id'] not in node_for:return
        ai,bi=node_for[a['id']],node_for[b['id']]
        if ai==bi:return
        key=tuple(sorted((ai,bi)))
        if key in links:return
        portal=[(ends[0][k]+ends[1][k])/2 for k in (0,1)]
        crossing=None
        if a['area']==2 or b['area']==2:
            near=sorted(crossings,key=lambda c:math.dist(c['center'],portal))
            if near and math.dist(near[0]['center'],portal)<12:crossing=near[0]['id']
        links[key]={'from':ai,'to':bi,'portal':portal,'crossing':crossing,
            'cost':math.dist([nodes[ai]['x'],nodes[ai]['z']],portal)+math.dist([nodes[bi]['x'],nodes[bi]['z']],portal)}
    for tile in tiles:
        local={p['local']:p for p in tile}
        for p in tile:
            if p['id'] not in node_for:continue
            for i,neighbor in enumerate(p['neighbors']):
                if not neighbor:continue
                a,b=p['polygon'][i],p['polygon'][(i+1)%len(p['polygon'])]
                if neighbor&0x8000:
                    axis=0 if abs(a[0]-b[0])<.001 else 1
                    const=(a[axis]+b[axis])/2
                    seams[(axis,round(const,3))].append((p,a,b))
                elif neighbor-1 in local:connect(p,local[neighbor-1],(a,b))
    for (axis,const),entries in seams.items():
        other=1-axis
        for i,(a,pa,qa) in enumerate(entries):
            for b,pb,qb in entries[i+1:]:
                if a['tile']==b['tile']:continue
                lo=max(min(pa[other],qa[other]),min(pb[other],qb[other]))
                hi=min(max(pa[other],qa[other]),max(pb[other],qb[other]))
                if hi-lo<.05:continue
                ea=[0,0];eb=[0,0];ea[axis]=eb[axis]=const;ea[other]=lo;eb[other]=hi
                connect(a,b,(ea,eb))
    edges=list(links.values());adj=[[] for _ in nodes]
    for e in edges:adj[e['from']].append((e['to'],e));adj[e['to']].append((e['from'],e))
    bins=defaultdict(list)
    for p in walk:
        for x in range(math.floor(p['x1']/4),math.floor(p['x2']/4)+1):
            for z in range(math.floor(p['z1']/4),math.floor(p['z2']/4)+1):bins[x,z].append(p)
    def valid(x,z):return any(inside(p['polygon'],x,z) for p in bins[math.floor(x/4),math.floor(z/4)])
    offsets=[(0,0)]+[(.36*math.cos(i*math.pi/4),.36*math.sin(i*math.pi/4)) for i in range(8)]
    def clear(x,z):return all(valid(x+dx,z+dz) for dx,dz in offsets)
    def visible(a,b):
        steps=max(1,math.ceil(math.dist(a,b)/.15))
        return all(clear(a[0]+(b[0]-a[0])*i/steps,a[1]+(b[1]-a[1])*i/steps) for i in range(steps+1))
    # Recast's mesh was eroded for a 0.2 m pedestrian radius. Add clearance
    # for the Go2's 0.46 m navigation footprint and modest tracking error.
    eligible=[clear(n['x'],n['z']) for n in nodes]
    edges=[e for e in edges if eligible[e['from']] and eligible[e['to']] and
        visible([nodes[e['from']]['x'],nodes[e['from']]['z']],e['portal']) and
        visible(e['portal'],[nodes[e['to']]['x'],nodes[e['to']]['z']])]
    adj=[[] for _ in nodes]
    for e in edges:adj[e['from']].append((e['to'],e));adj[e['to']].append((e['from'],e))
    def shorten(points):
        out=[points[0]];index=0
        while index<len(points)-1:
            far=min(len(points)-1,index+30)
            while far>index+1 and not visible(points[index],points[far]):far-=1
            out.append(points[far]);index=far
        return out
    rng=random.Random(2718);starts=[i for i in range(len(nodes)) if eligible[i] and adj[i]];rng.shuffle(starts);routes=[]
    for start in starts[:400]:
        costs={start:0};previous={};queue=[(0,start)]
        while queue:
            cost,at=heapq.heappop(queue)
            if cost!=costs[at] or cost>150:continue
            for other,edge in adj[at]:
                new=cost+edge['cost']
                if new<costs.get(other,float('inf')):
                    costs[other]=new;previous[other]=(at,edge);heapq.heappush(queue,(new,other))
        goals=[g for g,d in costs.items() if 35<d<135];rng.shuffle(goals)
        candidates=[]
        for goal in goals[:50]:
            chain=[goal];portals=[];cross=[];at=goal
            while at!=start:
                at,edge=previous[at];chain.append(at);portals.append(edge['portal'])
                if edge['crossing'] and (not cross or cross[-1]!=edge['crossing']):cross.append(edge['crossing'])
            chain.reverse();portals.reverse();cross.reverse()
            points=[[nodes[chain[0]]['x'],nodes[chain[0]]['z']]]
            for portal,idx in zip(portals,chain[1:]):points.extend([portal,[nodes[idx]['x'],nodes[idx]['z']]])
            points=shorten(points)
            length=sum(math.dist(a,b) for a,b in zip(points,points[1:]))
            candidates.append({'start':start,'goal':goal,'points':points,'crossings':cross,'length':length})
            if bool(cross)==bool(len(routes)%3):break
        if candidates:
            preferred=[r for r in candidates if bool(r['crossings'])==bool(len(routes)%3)]
            routes.append((preferred or candidates)[0])
        if len(routes)==20:break
    if len(routes)!=20:raise ValueError(f'Only {len(routes)} connected native navmesh routes')
    native_polys=[{k:p[k] for k in ('polygon','vertices','area','x1','x2','z1','z2','y')} for p in polys if p['area']!=0]
    for c in crossings:c.pop('routeEndpoints',None)
    xs=[v[0] for p in native_polys for v in p['polygon']];zs=[v[1] for p in native_polys for v in p['polygon']]
    return {'nodes':nodes,'edges':edges,'routes':routes,'navmesh':native_polys,'navmeshAgentRadius':radius,
            'bounds':{'x1':min(xs)-1,'x2':max(xs)+1,'z1':min(zs)-1,'z2':max(zs)+1},
            'walkingRoutes':[[[x,z,next((p['y'] for p in walk if inside(p['polygon'],x,z)),.15)] for x,z in r['points']]
                for r in routes]}
