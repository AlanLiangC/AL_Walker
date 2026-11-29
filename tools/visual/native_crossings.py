"""Associate native navigation crossing regions with painted crosswalks."""
import math


def associate(polys,crossings):
    # Rebuild generated unmarked regions from the mesh, preserving paint.
    crossings[:]=[c for c in crossings if c.get('paintPolygon',c['polygon'])]
    for c in crossings:
        c['paintPolygon']=c.get('paintPolygon',c['polygon'])
        c['polygons']=[c['paintPolygon']]
    crossing_polys=[p for p in polys if p['area']==2]
    unmatched=[]
    for poly in crossing_polys:
        center=[sum(v[i] for v in poly['polygon'])/len(poly['polygon']) for i in (0,1)]
        nearest=min(crossings,key=lambda c:math.dist(c['center'],center),default=None)
        if nearest is not None and math.dist(nearest['center'],center)<15:nearest['polygons'].append(poly['polygon'])
        else:unmatched.append(poly)
    clusters=[]
    for p in unmatched:
        near=[g for g in clusters if any(max(a['x1']-p['x2'],p['x1']-a['x2'],0)<.05 and
            max(a['z1']-p['z2'],p['z1']-a['z2'],0)<.05 for a in g)]
        if not near:clusters.append([p])
        else:
            base=near[0];base.append(p)
            for group in near[1:]:base.extend(group);clusters.remove(group)
    for i,group in enumerate(clusters):
        vertices=[v for p in group for v in p['polygon']]
        xs,zs=zip(*vertices);center=[(min(xs)+max(xs))/2,(min(zs)+max(zs))/2]
        crossings.append({'id':f'native-nav-crossing-{i}','road':'native-road','mode':'yield','phase':0,'speed':1.05,
            'name':'原生无标线礼让过街区','center':center,'polygon':group[0]['polygon'],
            'paintPolygon':[],'polygons':[p['polygon'] for p in group]})
    for c in crossings:
        vertices=[v for p in c['polygons'] for v in p]
        xs,zs=zip(*vertices)
        c.update(x1=min(xs),x2=max(xs),z1=min(zs),z2=max(zs))
        # A convex envelope is used only for approach-distance projection;
        # membership uses the precise union of native crossing polygons.
        points=sorted(set(tuple(v) for v in vertices))
        def cross(o,a,b):return (a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
        lower=[];upper=[]
        for p in points:
            while len(lower)>1 and cross(lower[-2],lower[-1],p)<=0:lower.pop()
            lower.append(p)
        for p in reversed(points):
            while len(upper)>1 and cross(upper[-2],upper[-1],p)<=0:upper.pop()
            upper.append(p)
        c['polygon']=[list(p) for p in lower[:-1]+upper[:-1]]
    return crossings
