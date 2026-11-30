"""Export CityNav-format map/navmesh/route JSONs from UnrealZoo 3.1.1 maps.

Queries UnrealZoo's DirectNavPointExporter (`vget /reachablepoints`) and
optional 3D occupancy grid (`vget /scene/occupancy_shared_region`), filters to
the verified street/plaza elevation band & largest connected component, and
writes compact CityNav-compatible map JSONs under `assets/visual/unrealzoo/`.
"""
import argparse
from collections import defaultdict, deque
from hashlib import blake2s
import heapq
import json
import math
from pathlib import Path
import random
import sys
import time

import numpy as np

from unrealzoo_city import (
    CIVILIAN_APP_IDS,
    DEFAULT_UNREALZOO_ROOT,
    UnrealZooServer,
)


DEFAULT_MAPS = (
    "DowntownWest",
    "JapanTrainStation_Optimised",
    "SuburbNeighborhood_Day",
)


def _load_track_config(root, map_name):
    cfg_path = root / "unrealzoo-gym/gym_unrealcv/envs/setting/Track" / f"{map_name}.json"
    if cfg_path.is_file():
        return json.loads(cfg_path.read_text())
    return {}


def _fetch_reachable_points(client, spacing_cm=250, min_clear_cm=180):
    raw = client.request(f"vget /reachablepoints {int(spacing_cm)} {int(min_clear_cm)}", timeout=25.0)
    data = json.loads(raw)
    pts = []
    for p in data.get("points") or []:
        if isinstance(p, dict):
            pts.append((float(p["x"]), float(p["y"]), float(p["z"])))
        elif len(p) >= 3:
            pts.append((float(p[0]), float(p[1]), float(p[2])))
    return np.asarray(pts, dtype=np.float64), data


def _probe_occupancy(client, center_cm, span_m=32.0, voxel_m=1.0):
    """Query UnrealCV Plus occupancy_shared_region around the district center if supported."""
    half = span_m / 2.0
    cmd = (
        f"vget /scene/occupancy_shared_region "
        f"{-half:.1f} {-half:.1f} 0.2 {half:.1f} {half:.1f} 3.2 {voxel_m:.2f} "
        f"{center_cm[0]:.1f} {center_cm[1]:.1f} {center_cm[2]:.1f} 0.0 0"
    )
    try:
        arr, meta = client.read_shared(cmd, timeout=15.0)
        occ_ratio = float(np.mean(arr > 0)) if arr.size else 0.0
        return {
            "available": True,
            "shape": list(arr.shape),
            "voxelMeters": voxel_m,
            "occupiedFraction": round(occ_ratio, 4),
            "originCm": [round(float(v), 2) for v in center_cm],
            "grid": arr,
            "meta": meta,
        }
    except Exception as err:
        return {"available": False, "reason": str(err)[:160], "grid": None}


def _select_street_points(pts_cm, track_cfg, max_span_m=160.0):
    """Filter raw reachable points to the primary outdoor street/plaza elevation & area."""
    if len(pts_cm) == 0:
        return pts_cm
    ra = track_cfg.get("reset_area")
    if ra and len(ra) >= 6:
        z_lo, z_hi = min(ra[4], ra[5]) - 120.0, max(ra[4], ra[5]) + 140.0
        z_mask = (pts_cm[:, 2] >= z_lo) & (pts_cm[:, 2] <= z_hi)
        if np.count_nonzero(z_mask) >= 40:
            pts_cm = pts_cm[z_mask]
        cx, cy = 0.5 * (ra[0] + ra[1]), 0.5 * (ra[2] + ra[3])
    else:
        # Fallback to dominant Z mode +/- 1.5m
        hist, edges = np.histogram(pts_cm[:, 2], bins=24)
        best_bin = int(np.argmax(hist))
        z_mid = 0.5 * (edges[best_bin] + edges[best_bin + 1])
        pts_cm = pts_cm[np.abs(pts_cm[:, 2] - z_mid) <= 150.0]
        cx, cy = float(np.median(pts_cm[:, 0])), float(np.median(pts_cm[:, 1]))

    # Keep points within max_span_m/2 of district center so the graph stays focused and compact
    half_cm = max_span_m * 50.0
    xy_mask = (np.abs(pts_cm[:, 0] - cx) <= half_cm) & (np.abs(pts_cm[:, 1] - cy) <= half_cm)
    if np.count_nonzero(xy_mask) >= 60:
        pts_cm = pts_cm[xy_mask]
    return pts_cm


def _build_grid_graph(pts_cm, spacing_m):
    """Snap points into a 2D walkable cell grid (CityNav Y-up meters) and keep largest component."""
    cell_map = {}
    for ux, uy, uz in pts_cm:
        # Convert Unreal Z-up cm -> CityNav Y-up meters
        x, y, z = ux / 100.0, uz / 100.0, uy / 100.0
        gx = int(round(x / spacing_m))
        gz = int(round(z / spacing_m))
        prev = cell_map.get((gx, gz))
        if prev is None:
            cell_map[(gx, gz)] = [x, y, z, 1]
        else:
            prev[0] += x
            prev[1] += y
            prev[2] += z
            prev[3] += 1

    cells = {
        k: (v[0] / v[3], v[1] / v[3], v[2] / v[3])
        for k, v in cell_map.items()
    }
    if not cells:
        return {}, {}

    # 8-connected adjacency with gentle step-height filter (<= 0.45 m)
    adj = defaultdict(list)
    for (gx, gz), (x, y, z) in cells.items():
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            nk = (gx + dx, gz + dz)
            if nk not in cells:
                continue
            # Avoid cutting across tight corners on diagonals
            if dx != 0 and dz != 0 and ((gx + dx, gz) not in cells or (gx, gz + dz) not in cells):
                continue
            nx, ny, nz = cells[nk]
            if abs(ny - y) > 0.45:
                continue
            dist = math.hypot(nx - x, nz - z)
            if dist <= spacing_m * 1.65:
                adj[(gx, gz)].append((nk, dist))

    # Extract largest connected component
    visited = set()
    best_comp = []
    for start in cells:
        if start in visited:
            continue
        comp = []
        q = deque([start])
        visited.add(start)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nb, _ in adj[cur]:
                if nb not in visited:
                    visited.add(nb)
                    q.append(nb)
        if len(comp) > len(best_comp):
            best_comp = comp

    keep = set(best_comp)
    cells = {k: cells[k] for k in keep}
    adj = {k: [(nb, d) for nb, d in adj[k] if nb in keep] for k in keep}
    return cells, adj


def _dijkstra(adj, start, goal):
    pq = [(0.0, start)]
    dist = {start: 0.0}
    prev = {}
    while pq:
        d, u = heapq.heappop(pq)
        if u == goal:
            path = []
            while u is not None:
                path.append(u)
                u = prev.get(u)
            path.reverse()
            return path, d
        if d > dist.get(u, 1e18):
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist.get(v, 1e18):
                dist[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd, v))
    return None, 0.0


def _simplify_waypoints(coords):
    """Keep start, goal, and significant turn points for crisp CityNav route waypoints."""
    if len(coords) <= 3:
        return coords
    out = [coords[0]]
    for i in range(1, len(coords) - 1):
        ax, _, az = out[-1]
        bx, _, bz = coords[i]
        cx, _, cz = coords[i + 1]
        v1 = (bx - ax, bz - az)
        v2 = (cx - bx, cz - bz)
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 < 1e-3 or n2 < 1e-3:
            continue
        cos_a = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
        if cos_a < 0.94 or n1 >= 14.0:
            out.append(coords[i])
    out.append(coords[-1])
    return out


def _count_turns(waypoints):
    turns = 0
    for i in range(1, len(waypoints) - 1):
        ax, _, az = waypoints[i - 1]
        bx, _, bz = waypoints[i]
        cx, _, cz = waypoints[i + 1]
        v1 = (bx - ax, bz - az)
        v2 = (cx - bx, cz - bz)
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 < 1e-3 or n2 < 1e-3:
            continue
        ang = math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))))
        if ang >= 22.0:
            turns += 1
    return turns


def export_map(server, root, map_name, out_dir, spacing_cm=250):
    t0 = time.perf_counter()
    server.load_map(map_name)
    client = server.client
    track_cfg = _load_track_config(root, map_name)

    raw_pts_cm, rp_meta = _fetch_reachable_points(client, spacing_cm=spacing_cm, min_clear_cm=180)
    street_pts_cm = _select_street_points(raw_pts_cm, track_cfg)
    spacing_m = spacing_cm / 100.0
    cells, adj = _build_grid_graph(street_pts_cm, spacing_m)
    if len(cells) < 20:
        raise RuntimeError(f"Map {map_name} yielded only {len(cells)} connected walkable cells")

    # Probe occupancy grid around median walkable point
    med_x = float(np.median([v[0] for v in cells.values()]))
    med_y = float(np.median([v[1] for v in cells.values()]))
    med_z = float(np.median([v[2] for v in cells.values()]))
    occ = _probe_occupancy(client, (med_x * 100.0, med_z * 100.0, med_y * 100.0))

    # Build indexed nodes, edges, and Recast-compatible square navmesh polygons
    ordered_keys = sorted(cells.keys())
    key_to_idx = {k: i for i, k in enumerate(ordered_keys)}
    nodes = []
    navmesh = []
    half = spacing_m * 0.52
    for i, k in enumerate(ordered_keys):
        x, y, z = cells[k]
        deg = len(adj[k])
        area = 1 if deg >= 4 else 2  # 1=open plaza/street, 2=narrow walkway/corridor
        nodes.append({"id": i, "x": round(x, 3), "y": round(y, 3), "z": round(z, 3), "area": area})
        poly = [
            [round(x - half, 3), round(z - half, 3)],
            [round(x + half, 3), round(z - half, 3)],
            [round(x + half, 3), round(z + half, 3)],
            [round(x - half, 3), round(z + half, 3)],
        ]
        verts = [[p[0], p[1], round(y, 3)] for p in poly]
        navmesh.append({
            "polygon": poly,
            "vertices": verts,
            "x1": poly[0][0], "x2": poly[2][0],
            "z1": poly[0][1], "z2": poly[2][1],
            "y": round(y, 3),
            "area": area,
        })

    edges = []
    seen_edges = set()
    for k, nbs in adj.items():
        u = key_to_idx[k]
        ux, _, uz = cells[k]
        for nk, dist in nbs:
            v = key_to_idx[nk]
            pair = (min(u, v), max(u, v))
            if pair in seen_edges:
                continue
            seen_edges.add(pair)
            vx, _, vz = cells[nk]
            edges.append({
                "from": pair[0],
                "to": pair[1],
                "length": round(dist, 3),
                "portal": [round(0.5 * (ux + vx), 3), round(0.5 * (uz + vz), 3)],
                "area": 1,
            })

    # Extract perimeter obstacle colliders (non-walkable grid cells bordering walkable streets)
    border_obs = set()
    for gx, gz in cells:
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nb = (gx + dx, gz + dz)
            if nb not in cells:
                border_obs.add((nb, cells[(gx, gz)][1]))
    # Merge adjacent obstacle cells along X runs for compact collider count
    obs_by_z = defaultdict(list)
    for (ox, oz), oy in border_obs:
        obs_by_z[oz].append((ox, oy))
    colliders = []
    cid = 0
    for oz, items in sorted(obs_by_z.items()):
        items.sort()
        run_start = run_end = items[0][0]
        run_y = items[0][1]
        for ox, oy in items[1:] + [(None, None)]:
            if ox is not None and ox <= run_end + 1:
                run_end = ox
            else:
                x1 = round((run_start - 0.45) * spacing_m, 3)
                x2 = round((run_end + 0.45) * spacing_m, 3)
                z1 = round((oz - 0.45) * spacing_m, 3)
                z2 = round((oz + 0.45) * spacing_m, 3)
                colliders.append({
                    "id": f"uzoo-obs-{cid}",
                    "kind": "building" if (x2 - x1) >= spacing_m * 2.0 else "barrier",
                    "x1": x1, "x2": x2, "z1": z1, "z2": z2,
                    "polygon": [[x1, z1], [x2, z1], [x2, z2], [x1, z2]],
                    "y": round(run_y, 3),
                    "height": 3.5,
                })
                cid += 1
                if ox is not None:
                    run_start = run_end = ox
                    run_y = oy

    # Identify open hub/crossing zones (high-degree walkable cells spaced >= 14m apart)
    hub_keys = sorted(
        [k for k in ordered_keys if len(adj[k]) >= 6],
        key=lambda k: -len(adj[k]),
    )
    crossings = []
    for k in hub_keys:
        x, y, z = cells[k]
        if any(math.hypot(x - c["center"][0], z - c["center"][1]) < 14.0 for c in crossings):
            continue
        r = spacing_m * 1.2
        crossings.append({
            "id": f"uzoo-crossing-{len(crossings)}",
            "road": f"{map_name}-corridor",
            "mode": "yield" if len(crossings) % 2 else "signal",
            "phase": len(crossings) % 2,
            "speed": 1.1,
            "name": f"{map_name} Junction {len(crossings) + 1}",
            "center": [round(x, 3), round(z, 3)],
            "x1": round(x - r, 3), "x2": round(x + r, 3),
            "z1": round(z - r, 3), "z2": round(z + r, 3),
            "polygon": [
                [round(x - r, 3), round(z - r, 3)],
                [round(x + r, 3), round(z - r, 3)],
                [round(x + r, 3), round(z + r, 3)],
                [round(x - r, 3), round(z + r, 3)],
            ],
        })
        if len(crossings) >= 8:
            break

    # Generate 12 diverse verified pedestrian routes (30m - 120m) via Dijkstra
    rng = random.Random(int.from_bytes(blake2s(map_name.encode(), digest_size=4).digest(), "little"))
    open_keys = [k for k in ordered_keys if len(adj[k]) >= 4] or ordered_keys
    routes = []
    walking_routes = []
    used_starts = []
    attempts = 0
    while len(routes) < 12 and attempts < 400:
        attempts += 1
        a = rng.choice(open_keys)
        b = rng.choice(open_keys)
        if a == b:
            continue
        ax, ay, az = cells[a]
        bx, by, bz = cells[b]
        straight = math.hypot(bx - ax, bz - az)
        if straight < 22.0 or straight > 110.0:
            continue
        if any(math.hypot(ax - sx, az - sz) < 6.0 for sx, sz in used_starts):
            continue
        path, length = _dijkstra(adj, a, b)
        if not path or length < 28.0 or length > 140.0:
            continue
        raw_coords = [cells[k] for k in path]
        wps = _simplify_waypoints(raw_coords)
        turns = _count_turns(wps)
        if turns < 1 and len(routes) < 8:
            continue
        used_starts.append((ax, az))

        # Pick 4-6 grounded pedestrian & 1-2 vehicle spawn anchors near the route
        ped_spawns = []
        step = max(1, len(path) // 6)
        for pi in range(step, len(path) - 1, step):
            px, py, pz = cells[path[pi]]
            nx, _, nz = cells[path[min(len(path) - 1, pi + 1)]]
            ped_spawns.append({
                "x": round(px, 3), "y": round(py, 3), "z": round(pz, 3),
                "yaw": round(math.atan2(nx - px, pz - nz), 4),
            })
            if len(ped_spawns) >= 6:
                break

        veh_spawns = []
        for k in path[2:-2:max(2, len(path) // 3)]:
            if len(adj[k]) >= 7:
                vx, vy, vz = cells[k]
                veh_spawns.append({"x": round(vx, 3), "y": round(vy, 3), "z": round(vz, 3), "yaw": 0.0})
                if len(veh_spawns) >= 2:
                    break

        rid = f"uzoo-{map_name.lower()}-r{len(routes) + 1:02d}"
        wp_dicts = [{"x": round(p[0], 3), "y": round(p[1], 3), "z": round(p[2], 3)} for p in wps]
        routes.append({
            "id": rid,
            "name": f"{map_name} Route {len(routes) + 1}",
            "start": wp_dicts[0],
            "goal": wp_dicts[-1],
            "waypoints": wp_dicts,
            "lengthMeters": round(length, 2),
            "turns": turns,
            "pedestrianSpawns": ped_spawns,
            "vehicleSpawns": veh_spawns,
        })
        walking_routes.append([[round(p[0], 3), round(p[2], 3), round(p[1], 3)] for p in wps])

    # Build straight wide-corridor driving routes for vehicles (cells with >= 7 neighbors)
    wide_keys = [k for k in ordered_keys if len(adj[k]) >= 7]
    driving_routes = []
    if len(wide_keys) >= 6:
        for _ in range(4):
            a = rng.choice(wide_keys)
            b = rng.choice(wide_keys)
            if a == b:
                continue
            path, length = _dijkstra(adj, a, b)
            if path and length >= 20.0:
                wps = _simplify_waypoints([cells[k] for k in path])
                driving_routes.append([[round(p[0], 3), round(p[2], 3), round(p[1], 3)] for p in wps])

    xs = [n["x"] for n in nodes]
    ys = [n["y"] for n in nodes]
    zs = [n["z"] for n in nodes]

    payload = {
        "version": f"unrealzoo-3.1.1-{map_name}-v1",
        "backend": "city-unrealzoo",
        "nativeMap": map_name,
        "source": {
            "package": "UnrealZoo_standalone_3.1.1",
            "engine": "UE 5.7 Linux",
            "license": "Apache-2.0 applies to unrealzoo-gym. Packaged map and actor assets use their respective terms.",
            "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "bounds": {
            "x1": round(min(xs) - spacing_m, 3),
            "x2": round(max(xs) + spacing_m, 3),
            "y1": round(min(ys), 3),
            "y2": round(max(ys), 3),
            "z1": round(min(zs) - spacing_m, 3),
            "z2": round(max(zs) + spacing_m, 3),
        },
        "resetAreaCm": track_cfg.get("reset_area"),
        "gridSpacingMeters": spacing_m,
        "civilianAppIds": list(CIVILIAN_APP_IDS),
        "nodes": nodes,
        "edges": edges,
        "navmesh": navmesh,
        "walkways": [],
        "roadStrips": [],
        "crossings": crossings,
        "colliders": colliders,
        "drivingRoutes": driving_routes,
        "walkingRoutes": walking_routes,
        "routes": routes,
        "occupancySummary": {k: v for k, v in occ.items() if k not in ("grid", "meta")},
        "geometryAudit": {
            "pointSource": "unrealzoo-direct-navpoint-exporter",
            "edgeSweepsVerified": False,
            "roadAndCrossingSemanticsVerified": False,
            "rawReachablePoints": int(len(raw_pts_cm)),
            "filteredStreetPoints": int(len(street_pts_cm)),
            "connectedWalkableNodes": int(len(nodes)),
            "exportSeconds": round(time.perf_counter() - t0, 2),
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{map_name}.json"
    out_path.write_text(json.dumps(payload, separators=(",", ":")) + "\n")
    summary = {
        "map": map_name,
        "file": str(out_path),
        "nodes": len(nodes),
        "edges": len(edges),
        "crossings": len(crossings),
        "colliders": len(colliders),
        "routes": len(routes),
        "drivingRoutes": len(driving_routes),
        "occupancyAvailable": occ["available"],
        "bytes": out_path.stat().st_size,
        "seconds": round(time.perf_counter() - t0, 2),
    }
    print(json.dumps(summary), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_UNREALZOO_ROOT)
    parser.add_argument("--output-dir", type=Path, default=Path("assets/visual/unrealzoo"))
    parser.add_argument("--gpu", default="1")
    parser.add_argument("--port", type=int, default=9012)
    parser.add_argument("--spacing-cm", type=int, default=250)
    parser.add_argument("--maps", nargs="+", default=list(DEFAULT_MAPS))
    args = parser.parse_args()

    server = UnrealZooServer(root=args.root, gpu=args.gpu, port=args.port, map_name=args.maps[0])
    summaries = []
    try:
        for map_name in args.maps:
            summaries.append(export_map(server, args.root, map_name, args.output_dir, spacing_cm=args.spacing_cm))
        manifest = {
            "version": "unrealzoo-3.1.1-catalog-v1",
            "backend": "city-unrealzoo",
            "civilianAppIds": list(CIVILIAN_APP_IDS),
            "maps": {s["map"]: {k: v for k, v in s.items() if k != "map"} for s in summaries},
        }
        (args.output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    finally:
        server.close()


if __name__ == "__main__":
    main()
