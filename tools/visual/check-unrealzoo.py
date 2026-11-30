"""Live smoke, FPS, multi-frame motion, multi-style, and worker-protocol verifier for UnrealZoo."""
import argparse
from bisect import bisect_right
from io import BytesIO
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
from PIL import Image, ImageDraw

from unrealzoo_city import (
    CIVILIAN_APP_IDS,
    DEFAULT_UNREALZOO_ROOT,
    STYLE_PRESETS,
    UnrealZooCity,
)


def _load_map_json(maps_dir, map_name):
    path = Path(maps_dir) / f"{map_name}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Exported UnrealZoo map JSON missing: {path} (run export-unrealzoo-city.py first)")
    return json.loads(path.read_text())


def _pick_vantage(map_data):
    """Select an open street/plaza route start + forward target from the exported nav graph."""
    # Prefer routes whose starting segment sits in an open area (many neighboring walkable nodes)
    nodes = map_data.get("nodes") or []
    best = None
    for route in map_data["routes"]:
        wps = route["waypoints"]
        start = wps[0]
        nxt = wps[1] if len(wps) > 1 else route["goal"]
        dx = nxt["x"] - start["x"]
        dz = nxt["z"] - start["z"]
        norm = max(1e-3, math.hypot(dx, dz))
        ux, uz = dx / norm, dz / norm
        # Score openness along first 14m ahead of start
        open_score = sum(
            1 for n in nodes
            if math.hypot(n["x"] - (start["x"] + ux * 7.0), n["z"] - (start["z"] + uz * 7.0)) <= 7.5
        )
        if best is None or open_score > best[0]:
            eye = [start["x"], start["y"] + 1.55, start["z"]]
            target = [start["x"] + ux * 12.0, start["y"] + 1.35, start["z"] + uz * 12.0]
            best = (open_score, route, eye, target, (ux, uz))
    _, route, eye, target, vec = best
    return route, eye, target, vec


def _build_scene_state(map_name, route, eye, target, ux, uz, tick, look="daylight", image_format="jpeg", native_sensors=False):
    """Build a realistic CityNav state with walking civilians + grounded civilian vehicles."""
    start = route["start"]
    rx, rz = -uz, ux  # right vector in horizontal plane
    t = tick * (1.0 / 30.0)
    speed = 1.35

    actors = []
    # 5 diverse civilian pedestrians (4 walking naturally + 1 stationary/conversing)
    ped_specs = [
        ("ped-f1", "pedestrian:female-1", 4.5, -1.2, 1.0, False),
        ("ped-m1", "pedestrian:male-1",   6.8,  1.1, -0.9, False),
        ("ped-f2", "pedestrian:female-2", 9.0, -0.4, 0.8, False),
        ("ped-m2", "pedestrian:male-2",   5.5,  2.0, 0.0, True),
        ("ped-m3", "pedestrian:male-3",  11.5,  0.9, 1.0, False),
    ]
    for pid, mesh, fwd0, lat, dir_sign, stationary in ped_specs:
        fwd = fwd0 + dir_sign * speed * t * 0.5
        px = start["x"] + ux * fwd + rx * lat
        pz = start["z"] + uz * fwd + rz * lat
        direction = dir_sign or -1.0
        yaw = math.atan2(ux * direction, -uz * direction)
        row = {
            "id": pid,
            "mesh": mesh,
            "x": px,
            "y": start["y"],
            "z": pz,
            "yaw": yaw,
            "stride": 0 if stationary else 1,
            "walkPose": 0 if stationary else int((tick // 3) % 8),
            "walkPhase": None if stationary else ((tick * 0.04) % 1.0),
        }
        if stationary:
            row["socialPose"] = "converse"
        actors.append(row)

    # 2 grounded civilian vehicles placed along corridor ahead
    veh_specs = [
        ("veh-taxi-1", "vehicle:taxi",  14.5,  2.6, 0.4),
        ("veh-sedan-1", "vehicle:sedan", 18.0, -2.5, -0.35),
    ]
    for vid, mesh, fwd0, lat, v_dir in veh_specs:
        fwd = fwd0 + v_dir * 2.2 * t
        vx = start["x"] + ux * fwd + rx * lat
        vz = start["z"] + uz * fwd + rz * lat
        direction = 1 if v_dir >= 0 else -1
        yaw = math.atan2(ux * direction, -uz * direction)
        actors.append({
            "id": vid, "mesh": mesh,
            "x": vx, "y": start["y"], "z": vz, "yaw": yaw,
        })

    return {
        "episodeId": f"check-{map_name.lower()}",
        "scene": f"unrealzoo:{map_name}",
        "nativeMap": map_name,
        "seed": 42,
        "domain": "clear",
        "look": look,
        "tick": tick,
        "renderTime": t,
        "imageFormat": image_format,
        "nativeSensors": native_sensors,
        "signals": {},
        "camera": {"eye": eye, "target": target, "fov": 75.0, "far": 180.0},
        "actors": actors,
    }


def _decode_image(data):
    return Image.open(BytesIO(data)).convert("RGB")


def _label_tile(img, text, size=(480, 270)):
    tile = img.resize(size, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(tile)
    draw.rectangle((0, 0, max(150, len(text) * 9 + 16), 28), fill=(12, 16, 24))
    draw.text((8, 7), text, fill=(255, 240, 120))
    return tile


def replay_route(args):
    manifest = json.loads((args.maps_dir / "manifest.json").read_text())
    match = next(((name, route) for name in manifest["maps"]
                  for route in _load_map_json(args.maps_dir, name)["routes"] if route["id"] == args.route), None)
    if match is None:
        raise ValueError(f"Unknown UnrealZoo route: {args.route}")
    map_name, route = match
    points = [tuple(point[key] for key in ("x", "y", "z")) for point in route["waypoints"]]
    distances = [0.0]
    for before, after in zip(points, points[1:]):
        distances.append(distances[-1] + math.hypot(after[0] - before[0], after[2] - before[2]))

    def position(along):
        along = min(along, distances[-1])
        index = min(bisect_right(distances, along) - 1, len(points) - 2)
        fraction = (along - distances[index]) / (distances[index + 1] - distances[index])
        return [a + (b - a) * fraction for a, b in zip(points[index], points[index + 1])]

    def frame(tick):
        # Keep space for a look-ahead point at the last frame of the replay.
        along = min(tick * .05 * 1.25, distances[-1] - .05)
        eye = position(along)
        target = position(along + 1.6)
        eye[1] += .75
        target[1] += .75
        return {"episodeId": route["id"], "nativeMap": map_name, "seed": 7, "tick": tick,
                "look": args.look, "imageFormat": "jpeg", "actors": [], "signals": {},
                "camera": {"eye": eye, "target": target, "fov": 70, "far": 150}}

    city = UnrealZooCity(root=args.root, gpu=args.gpu, port=args.port, map_name=map_name)
    try:
        city.capture(frame(0))
        start = time.perf_counter()
        elapsed = 0.0
        tick = 0
        samples = []
        while elapsed < args.seconds and tick * .05 * 1.25 < distances[-1] - .05:
            state = frame(tick)
            _, data = city.capture(state)
            if tick % 100 == 0:
                name = f"{route['id']}-{args.look}-{tick:04d}.jpg"
                (args.out_dir / name).write_bytes(data)
                samples.append({"image": name, "eye": state["camera"]["eye"], "tick": tick})
            tick += 1
            elapsed = time.perf_counter() - start
    finally:
        city.close()
    summary = {"map": map_name, "route": route["id"], "look": args.look,
               "frames": tick, "seconds": round(elapsed, 2), "fps": round(tick / elapsed, 2),
               "cameraTraveledMeters": round(max(0,tick - 1) * .0625, 2), "samples": samples}
    (args.out_dir / "route-replay.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary), flush=True)


def test_worker_protocol(root, maps_dir, gpu, port):
    """Verify unrealzoo-city-worker.py stdin/stdout CITYNAV protocol end-to-end."""
    worker = Path(__file__).with_name("unrealzoo-city-worker.py")
    env = {
        **os.environ,
        "CITYNAV_UNREALZOO_GPU": str(gpu),
        "CITYNAV_UNREALZOO_PORT": str(port),
        "CITYNAV_UNREALZOO_MAP": "DowntownWest",
    }
    proc = subprocess.Popen(
        [sys.executable, str(worker), str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        while True:
            line = proc.stdout.readline()
            if not line:
                err = proc.stderr.read().decode(errors="replace")
                raise RuntimeError(f"Worker exited before ready: {err[-400:]}")
            if line.startswith(b"CITYNAV "):
                ready = json.loads(line[8:])
                assert ready.get("ready") is True, f"Unexpected ready payload: {ready}"
                break

        map_data = _load_map_json(maps_dir, "DowntownWest")
        route, eye, target, (ux, uz) = _pick_vantage(map_data)

        for job_id, fmt, sensors in (("j1", "jpeg", False), ("j2", "png", True)):
            state = _build_scene_state("DowntownWest", route, eye, target, ux, uz, tick=0, look="daylight", image_format=fmt, native_sensors=sensors)
            proc.stdin.write((json.dumps({"id": job_id, "state": state}) + "\n").encode())
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("Worker closed stdout mid-job")
                if line.startswith(b"CITYNAV "):
                    meta = json.loads(line[8:])
                    break
            assert meta.get("id") == job_id and "error" not in meta, f"Worker error: {meta}"
            payload = proc.stdout.read(meta["bytes"])
            assert len(payload) == meta["bytes"] and len(payload) > 4096
            img = _decode_image(payload)
            assert img.size == (960, 540), f"Bad size: {img.size}"
            if fmt == "jpeg":
                assert payload[:2] == b"\xff\xd8" and meta["contentType"] == "image/jpeg"
            else:
                assert payload[:8] == b"\x89PNG\r\n\x1a\n" and meta["contentType"] == "image/png"
            if sensors:
                ns = meta.get("nativeSensors")
                assert ns and len(ns["depthMeters"]) == 256 * 144, "Invalid depthMeters"
                assert any(0.1 < distance < 50 for distance in ns["depthMeters"]), "No geometry in depth pass"
        print("WORKER PROTOCOL: PASS (JPEG + PNG + 256x144 camera depth)", flush=True)
    finally:
        if proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_UNREALZOO_ROOT)
    parser.add_argument("--maps-dir", type=Path, default=Path("assets/visual/unrealzoo"))
    parser.add_argument("--out-dir", type=Path, default=Path("/tmp/unrealzoo_check_out"))
    parser.add_argument("--gpu", default="1")
    parser.add_argument("--port", type=int, default=9012)
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--skip-worker-test", action="store_true")
    parser.add_argument("--route", help="Replay a catalog route with the UnrealZoo camera")
    parser.add_argument("--seconds", type=float, default=30, help="Maximum capture duration for --route")
    parser.add_argument("--look", choices=STYLE_PRESETS, default="daylight", help="Appearance for --route")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.route:
        if args.seconds <= 0:
            parser.error("--seconds must be positive")
        return replay_route(args)
    if not args.skip_worker_test:
        test_worker_protocol(args.root, args.maps_dir, args.gpu, args.port)

    dw_data = _load_map_json(args.maps_dir, "DowntownWest")
    route, eye, target, (ux, uz) = _pick_vantage(dw_data)

    city = UnrealZooCity(root=args.root, gpu=args.gpu, port=args.port, map_name="DowntownWest")
    results = {"civilianWhitelist": list(CIVILIAN_APP_IDS), "maps": {}, "styles": {}}
    try:
        # 1. Warmup + multi-frame pedestrian/vehicle motion & sustained FPS test (DowntownWest)
        for tick in range(5):
            city.capture(_build_scene_state("DowntownWest", route, eye, target, ux, uz, tick=tick, look="daylight"))

        motion_tiles = []
        frame_ms = []
        t_start = time.perf_counter()
        for i in range(args.frames):
            tick = 5 + i
            meta, data = city.capture(_build_scene_state("DowntownWest", route, eye, target, ux, uz, tick=tick, look="daylight", image_format="jpeg"))
            frame_ms.append(meta["ms"])
            if i == 0:
                _decode_image(data).save(args.out_dir / "unrealzoo_downtownwest_live.png")
            if i in (0, 15, 30, 45):
                motion_tiles.append(_label_tile(_decode_image(data), f"tick={tick} ({meta['ms']:.1f}ms)"))
        total_s = time.perf_counter() - t_start
        fps_dw = args.frames / total_s
        p95_dw = float(np.percentile(frame_ms, 95))
        results["maps"]["DowntownWest"] = {
            "fps": round(fps_dw, 2),
            "meanMs": round(float(np.mean(frame_ms)), 2),
            "p95Ms": round(p95_dw, 2),
        }
        print(f"BENCH DowntownWest ({args.frames} frames, 5 peds + 2 cars, JPEG): {fps_dw:.2f} FPS, mean={np.mean(frame_ms):.1f}ms, P95={p95_dw:.1f}ms", flush=True)

        if len(motion_tiles) == 4:
            strip = Image.new("RGB", (960, 540))
            strip.paste(motion_tiles[0], (0, 0))
            strip.paste(motion_tiles[1], (480, 0))
            strip.paste(motion_tiles[2], (0, 270))
            strip.paste(motion_tiles[3], (480, 270))
            strip.save(args.out_dir / "unrealzoo_motion_sequence.png")

        # 2. Render all 10 CityNav visual styles on DowntownWest
        style_names = list(STYLE_PRESETS.keys())
        style_tiles = []
        for idx, look in enumerate(style_names):
            st = _build_scene_state("DowntownWest", route, eye, target, ux, uz, tick=20 + idx, look=look, image_format="jpeg")
            # Warm one frame after style switch for engine light update, then time second frame
            city.capture(st)
            meta, data = city.capture(st)
            img = _decode_image(data)
            mean_rgb = [round(float(v), 1) for v in np.asarray(img).mean(axis=(0, 1))]
            results["styles"][look] = {"ms": round(meta["ms"], 2), "meanRgb": mean_rgb}
            style_tiles.append(_label_tile(img, f"{look} ({meta['ms']:.1f}ms)", size=(384, 216)))
            if look in ("golden-hour", "rainy-night", "light-snow"):
                img.save(args.out_dir / f"unrealzoo_style_{look}.png")
        grid = Image.new("RGB", (384 * 5, 216 * 2))
        for i, tile in enumerate(style_tiles):
            grid.paste(tile, ((i % 5) * 384, (i // 5) * 216))
        grid.save(args.out_dir / "unrealzoo_10_styles.png")
        print("STYLES 10/10 rendered -> unrealzoo_10_styles.png", flush=True)

        # 3. Verify additional exported maps (JapanTrainStation_Optimised, SuburbNeighborhood_Day)
        for mname in ("JapanTrainStation_Optimised", "SuburbNeighborhood_Day"):
            mdata = _load_map_json(args.maps_dir, mname)
            mroute, meye, mtarget, (mux, muz) = _pick_vantage(mdata)
            # Warmup
            for tick in range(4):
                city.capture(_build_scene_state(mname, mroute, meye, mtarget, mux, muz, tick=tick, look="daylight"))
            ms_list = []
            t0 = time.perf_counter()
            for i in range(30):
                meta, data = city.capture(_build_scene_state(mname, mroute, meye, mtarget, mux, muz, tick=4 + i, look="daylight"))
                ms_list.append(meta["ms"])
                if i == 0:
                    _decode_image(data).save(args.out_dir / f"unrealzoo_{mname.lower()}_live.png")
            fps_m = 30.0 / (time.perf_counter() - t0)
            results["maps"][mname] = {
                "fps": round(fps_m, 2),
                "meanMs": round(float(np.mean(ms_list)), 2),
                "p95Ms": round(float(np.percentile(ms_list, 95)), 2),
            }
            print(f"BENCH {mname:28s}: {fps_m:.2f} FPS, mean={np.mean(ms_list):.1f}ms, P95={np.percentile(ms_list, 95):.1f}ms", flush=True)

        (args.out_dir / "unrealzoo_check_report.json").write_text(json.dumps(results, indent=2) + "\n")
        print("SUMMARY:", json.dumps(results, indent=2), flush=True)
        assert fps_dw >= 25.0, f"DowntownWest FPS too low: {fps_dw:.2f}"
    finally:
        city.close()


if __name__ == "__main__":
    main()
