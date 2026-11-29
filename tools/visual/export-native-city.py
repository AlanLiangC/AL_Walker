"""Derive CityNav navigation and collision proxies from the native CARLA map."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics

from native_city import NativeServer
from native_navmesh import routes_from_mesh, street_level
from native_vehicle_catalog import measure as measure_vehicles
from native_routes import driving_routes as closed_driving_routes


def point(location):
    return [round(location.x,4),round(location.y,4),round(location.z,4)]


def strip(a,b,width):
    dx,dz=b[0]-a[0],b[1]-a[1]
    span=math.hypot(dx,dz)
    if span<.02:return None
    nx,nz=-dz/span*width/2,dx/span*width/2
    polygon=[[a[0]+nx,a[1]+nz],[b[0]+nx,b[1]+nz],[b[0]-nx,b[1]-nz],[a[0]-nx,a[1]-nz]]
    xs,zs=zip(*polygon)
    return {"x1":min(xs),"x2":max(xs),"z1":min(zs),"z2":max(zs),"polygon":polygon,
            "a":a,"b":b,"width":width}


def compact(data):
    """Keep robot-height collision geometry in the actual navigation region.

    The original meshes continue to render in CARLA. Upper-floor facade pieces
    must not become invisible ground obstacles in the navigation simulator.
    """
    original=data.get('geometryAudit',{}).get('originalObjects',len(data['colliders']));bounds=data['bounds']
    ground=statistics.median(n['y'] for n in data['nodes'])
    data['colliders']=[o for o in data['colliders'] if
        o['y']<ground+1.8 and o['y']+o['height']>ground+.12 and
        o['x2']>bounds['x1']-5 and o['x1']<bounds['x2']+5 and
        o['z2']>bounds['z1']-5 and o['z1']<bounds['z2']+5]
    data['geometryAudit']={'originalObjects':original,'navigationProxies':len(data['colliders']),
        'groundMedian':ground,'proxyTop':ground+1.8,
        'note':'Original native meshes render unchanged; these are conservative navigation proxies.'}
    def rounded(value):
        if isinstance(value,float):return round(value,4)
        if isinstance(value,list):return [rounded(v) for v in value]
        if isinstance(value,dict):return {k:rounded(v) for k,v in value.items()}
        return value
    return rounded(data)


def export(server,root,output,region=None):
    c,world=server.carla,server.world
    native=world.get_map();driving=native.generate_waypoints(2.0)
    town=Path(native.name).name
    def within(x,z,margin=0):
        return region is None or region[0]-margin<=x<=region[2]+margin and region[1]-margin<=z<=region[3]+margin
    driving=[w for w in driving if within(w.transform.location.x,w.transform.location.y,4)]
    if region is not None and server.partitioned:
        x,z=(region[0]+region[2])/2,(region[1]+region[3])/2
        nearest=min((w.transform.location for w in driving),
                    key=lambda p:math.hypot(x-p.x,z-p.y),default=None)
        server.stream_at(x,z,nearest.z if nearest else 0)
        for _ in range(40):world.tick()
    print(json.dumps({'stage':'map-topology','drivingWaypoints':len(driving)}),flush=True)
    walks={};lanes=defaultdict(dict)
    for w in driving if region is None else ():
        for side in ("get_left_lane","get_right_lane"):
            current=w
            visited=set()
            for _ in range(8):
                current=getattr(current,side)()
                if current is None or current.id in visited:break
                visited.add(current.id)
                if current.lane_type==c.LaneType.Sidewalk:
                    key=(current.road_id,current.section_id,current.lane_id,round(current.s,1))
                    walks[key]=current
    if not walks and region is None:raise RuntimeError("Map exposes no sidewalk lanes")
    print(json.dumps({'stage':'sidewalk-ground','sidewalkWaypoints':len(walks)}),flush=True)
    nodes=[];node_lanes=[]
    for key,w in sorted(walks.items()):
        p=point(w.transform.location)
        # Query the rendered map's ground collision rather than assuming the
        # OpenDRIVE road elevation also describes a raised sidewalk.
        hits=world.cast_ray(c.Location(x=p[0],y=p[1],z=p[2]+.7),c.Location(x=p[0],y=p[1],z=p[2]-.7))
        floors=[h.location.z for h in hits if p[2]-.65<h.location.z<p[2]+.35]
        if floors:p[2]=round(max(floors),4)
        i=len(nodes);nodes.append({"index":i,"x":p[0],"z":p[1],"y":p[2],"width":float(w.lane_width)})
        if i and i%250==0:print(json.dumps({'groundSamples':i}),flush=True)
        lanes[key[:3]][key[3]]=i;node_lanes.append(key[:3])
    walkways=[];edges=[];walking_routes=[]
    def connect(a,b,crossing=None):
        if a==b:return
        span=math.hypot(nodes[a]["x"]-nodes[b]["x"],nodes[a]["z"]-nodes[b]["z"])
        if span<.02:return
        edges.append({"from":a,"to":b,"cost":span+(8 if crossing else 0),"crossing":crossing})
        if not crossing:
            pa=[nodes[a][k] for k in ("x","z","y")];pb=[nodes[b][k] for k in ("x","z","y")]
            shape=strip(pa,pb,max(.9,min(nodes[a]["width"],nodes[b]["width"])))
            if shape:walkways.append(shape)
    for entries in lanes.values():
        ordered=[i for _,i in sorted(entries.items())]
        points=[[nodes[i][k] for k in ('x','z','y')] for i in ordered]
        if len(points)>5:walking_routes.append(points)
        for a,b in zip(ordered,ordered[1:]):
            if math.hypot(nodes[a]["x"]-nodes[b]["x"],nodes[a]["z"]-nodes[b]["z"])<4.2:connect(a,b)
    # Join native sidewalk lane endpoints through small corner gaps. Long road
    # traversals are only connected through the explicit crosswalks below.
    degree=[0]*len(nodes)
    for e in edges:degree[e["from"]]+=1;degree[e["to"]]+=1
    ends=[i for i,n in enumerate(degree) if n<2]
    for k,a in enumerate(ends):
        for b in ends[k+1:]:
            if node_lanes[a]==node_lanes[b]:continue
            if math.hypot(nodes[a]["x"]-nodes[b]["x"],nodes[a]["z"]-nodes[b]["z"])<2.8:connect(a,b)
    raw=native.get_crosswalks();polygons=[];pending=[]
    for location in raw:
        p=[location.x,location.y]
        if len(pending)>2 and math.dist(p,pending[0])<.01:
            polygons.append(pending);pending=[]
        else:pending.append(p)
    crossings=[];traffic_lights=[a.get_location() for a in world.get_actors().filter('traffic.traffic_light*')]
    for polygon in polygons:
        if len(polygon)!=4:continue
        a,b,d,e=polygon
        if math.dist(a,b)>math.dist(b,d):
            ends2=[[(a[k]+e[k])/2 for k in (0,1)],[(b[k]+d[k])/2 for k in (0,1)]]
        else:ends2=[[(a[k]+b[k])/2 for k in (0,1)],[(d[k]+e[k])/2 for k in (0,1)]]
        xs,zs=zip(*polygon);center=[sum(xs)/4,sum(zs)/4]
        if not within(*center,8):continue
        if nodes:
            indexes=[min(range(len(nodes)),key=lambda i:math.hypot(nodes[i]["x"]-p[0],nodes[i]["z"]-p[1])) for p in ends2]
            if indexes[0]==indexes[1] or any(math.hypot(nodes[i]["x"]-p[0],nodes[i]["z"]-p[1])>5 for i,p in zip(indexes,ends2)):continue
        mode='signal' if any(math.hypot(p.x-center[0],p.y-center[1])<25 for p in traffic_lights) else 'yield'
        crossing={"x1":min(xs),"x2":max(xs),"z1":min(zs),"z2":max(zs),"polygon":polygon,
            "id":f"native-crossing-{len(crossings)}","road":"native-road","mode":mode,
            "phase":0,"speed":1.05,"name":"原生街区"+('信控横道' if mode=='signal' else '无灯横道'),"center":center}
        crossings.append(crossing)
        if nodes:connect(*indexes,crossing["id"])
    road_strips=[]
    for w in driving:
        for nxt in w.next(2):
            shape=strip(point(w.transform.location),point(nxt.transform.location),float(w.lane_width))
            if shape:road_strips.append(shape)
    colliders=[];seen=set()
    label_kinds={"Buildings":"building","Walls":"alley-wall","Fences":"barrier","Poles":"pole", "TrafficSigns":"pole","Static":"barrier"}
    for name,kind in label_kinds.items():
        label=getattr(c.CityObjectLabel,name,None)
        if label is None:continue
        for obj in world.get_environment_objects(label):
            if obj.id in seen:continue
            seen.add(obj.id);bb=obj.bounding_box
            if not within(bb.location.x,bb.location.y,max(bb.extent.x,bb.extent.y)+5):continue
            if bb.extent.z<.13 or min(bb.extent.x,bb.extent.y)<.02:continue
            if name=="Static" and max(bb.extent.x,bb.extent.y)>2.5:continue
            yaw=math.radians(bb.rotation.yaw);co,si=math.cos(yaw),math.sin(yaw)
            polygon=[[bb.location.x+x*co-y*si,bb.location.y+x*si+y*co]
                for x,y in [(-bb.extent.x,-bb.extent.y),(bb.extent.x,-bb.extent.y),
                            (bb.extent.x,bb.extent.y),(-bb.extent.x,bb.extent.y)]]
            xs,zs=zip(*polygon)
            colliders.append({"id":"native-"+str(obj.id),"name":obj.name,"kind":kind,
                "x1":min(xs),"x2":max(xs),"z1":min(zs),"z2":max(zs),"polygon":polygon,
                "y":bb.location.z-bb.extent.z,"height":bb.extent.z*2})
    # Store complete lane-following loops for the authoritative vehicle driver.
    driving_routes=closed_driving_routes(native,region)
    xs=[n["x"] for n in nodes] or [region[0],region[2]];zs=[n["z"] for n in nodes] or [region[1],region[3]]
    data={"version":"carla-1.0-town10-v1","nativeMap":native.name,"source":json.loads((root/"source.json").read_text()),
          "bounds":{"x1":min(xs)-3,"x2":max(xs)+3,"z1":min(zs)-3,"z2":max(zs)+3},
          "nodes":nodes,"edges":edges,"walkways":walkways,"roadStrips":road_strips,
          "crossings":crossings,"colliders":colliders,"drivingRoutes":driving_routes,
          "walkingRoutes":walking_routes,"routes":[]}
    nav_root=(root/'nav').resolve();nav_root.mkdir(exist_ok=True)
    server.client.set_files_base_folder(str(nav_root))
    server.client.get_required_files('Nav',True)
    nav_file=next(nav_root.rglob(Path(native.name).name+'.bin'))
    # Town_C's generation mesh also includes upper terraces and rooftops.
    # This district is on the street plane, within two metres of the road deck.
    elevation_cap=statistics.median(s['a'][2] for s in road_strips)+2 if town=='Town_C' and region else None
    level=(lambda p:p['y']<=elevation_cap) if elevation_cap is not None else None
    if town=='Town15' and region:
        level=street_level(road_strips)
        data['routeHeightStep']=.25
    data.update(routes_from_mesh(nav_file,crossings,region,level))
    if elevation_cap is not None:
        data['streetElevationCap']=elevation_cap
        data['routeEndpointAreas']=[1]
    data['version']=f'carla-1.0-{town}-navmesh-v3'
    if town not in ('Town10HD_Opt','Town12','Town15'):
        data['source']=json.loads((root/'additional-maps-source.json').read_text())
    for poly in data['navmesh']:
        x=sum(p[0] for p in poly['polygon'])/len(poly['polygon'])
        z=sum(p[1] for p in poly['polygon'])/len(poly['polygon']);y=poly['y']
        hits=world.cast_ray(c.Location(x=x,y=z,z=y+.5),c.Location(x=x,y=z,z=y-.8))
        floors=[h.location.z for h in hits if str(h.label).split('.')[-1] in ('Roads','Sidewalks','Ground','Terrain')]
        if not floors:floors=[h.location.z for h in hits if y-.8<h.location.z<y+.15]
        if floors:
            poly['recastY']=poly['y'];poly['y']=max(floors)
            for v in poly['vertices']:v[2]+=poly['y']-poly['recastY']
    data['groundProjection']='native-world.cast_ray'
    data['vehicleBlueprints']=measure_vehicles(world,c)
    data=compact(data)
    data['geometryAudit'].update(collisionAuthority='native-pedestrian-navmesh',
        proxyRole='occlusion and diagnostic drawing; native sensors raycast the original scene')
    runtime_map=root/'map.json' if town=='Town10HD_Opt' else root/'maps'/f'{town}.json'
    runtime_map.parent.mkdir(exist_ok=True)
    runtime_map.write_text(json.dumps(data,separators=(",",":"))+"\n")
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(f'// Derived from CARLA 1.0 {town} (CVC/UAB, CC-BY assets).\nexport default '+json.dumps(data,separators=(",",":"))+';\n')
    print(json.dumps({"map":native.name,"nodes":len(data["nodes"]),"edges":len(data["edges"]),"crossings":len(data["crossings"]),
        "colliders":len(data["colliders"]),"drivingRoutes":len(driving_routes),"bytes":output.stat().st_size}),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path('.eden/carla'))
    parser.add_argument("--output",type=Path,default=Path('src/native-city-map.mjs'))
    parser.add_argument("--gpu",default='3')
    parser.add_argument('--town',default='Town10HD_Opt')
    parser.add_argument('--region',type=float,nargs=4,metavar=('X1','Z1','X2','Z2'))
    args=parser.parse_args();server=NativeServer(args.root.resolve(),args.gpu,town=args.town)
    try:export(server,args.root.resolve(),args.output,args.region)
    finally:server.close()
