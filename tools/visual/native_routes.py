"""Closed lane-following routes, with no teleport from a truncated endpoint."""
import random


def driving_routes(native,region=None):
    randomizer=random.Random(2718);result=[]
    spawns=native.get_spawn_points()
    if region is not None:
        west,south,east,north=region
        spawns=[s for s in spawns if west<=s.location.x<=east and south<=s.location.y<=north]
    stride=max(1,len(spawns)//(24 if region else 12))
    for start in spawns[::stride]:
        waypoint=native.get_waypoint(start.location);seen={};points=[]
        for _ in range(5000):
            key=(waypoint.road_id,waypoint.section_id,waypoint.lane_id,round(waypoint.s/2))
            if key in seen and len(points)-seen[key]>25:
                loop=points[seen[key]:]
                result.append(loop+[loop[0]])
                break
            seen[key]=len(points)
            p=waypoint.transform.location
            points.append([round(p.x,4),round(p.y,4),round(p.z,4)])
            choices=waypoint.next(2)
            if not choices:
                if region is None:raise RuntimeError('Native vehicle route reached a dead end')
                break
            waypoint=randomizer.choice(choices)
        else:
            if region is None:raise RuntimeError('Unable to find a closed native vehicle route')
        if len(result)==12:break
    return result
