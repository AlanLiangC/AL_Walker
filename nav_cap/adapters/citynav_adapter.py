"""Strictly physical sensor adapter for AL_Walker / CityNav.

Communicates directly with `tools/social/worker.mjs` and (when an endpoint is
provided) the UE5/CARLA photo-rendering service (`city-native` or `city-ue`).
Zero ground-truth actor/signal/road state is ever passed into RawSensorBundle.
"""
from __future__ import annotations

from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
from typing import Any
import uuid

import cv2
import numpy as np
from PIL import Image
import requests

from nav_cap.types import ROBOT_SPECS, RawSensorBundle
from services.eden.photo_packet import MEDIA_TYPE, unpack_frame


DEFAULT_SENSOR_SUITE: list[dict[str, Any]] = [
    {"id": "front", "type": "rgb", "height": 0.66, "forward": 0.25, "fov": 86},
    {"id": "depth", "type": "depth", "height": 0.66, "forward": 0.25, "fov": 86},
    {"id": "scan", "type": "lidar", "height": 0.55, "fov": 240, "range": 35, "rays": 361},
    {"id": "imu", "type": "imu", "rateHz": 20, "latencyMs": 0, "exact": True},
    {"id": "gps", "type": "gps", "rateHz": 20, "latencyMs": 0, "exact": True},
]


class CityNavPhysicalAdapter:
    """Zero-GT physical sensor wrapper over CityNav worker + rendered visual service."""

    def __init__(
        self,
        episode: str = "native-01-s01",
        robot: str = "go2",
        *,
        endpoint: str | None = None,
        method: str | None = None,
        presentation: str | None = None,
        ticks: int = 1,
        sensors: list[dict[str, Any]] | None = None,
        terminate_on_critical: bool = True,
        native_sensors: bool | None = None,
        eval_track: str | None = None,
        project_root: Path | None = None,
    ) -> None:
        if robot not in ROBOT_SPECS:
            raise ValueError(f"Unknown robot '{robot}'; expected one of {list(ROBOT_SPECS)}")
        self.episode = episode
        self.robot = robot
        self.endpoint = endpoint.rstrip("/") if endpoint else None
        self.method = method or ("city-native" if episode.startswith("native-") else "city-ue")
        if presentation not in (None, "standard", "cinematic"):
            raise ValueError("Unknown lighting mode")
        self.presentation = presentation  # None follows the renderer's default.
        self.ticks = int(ticks)
        self.sensors = sensors if sensors is not None else [dict(s) for s in DEFAULT_SENSOR_SUITE]
        self.terminate_on_critical = bool(terminate_on_critical)
        # RGB-only clients skip the native lidar and depth transfer.
        self.native_sensors = True if native_sensors is None else bool(native_sensors)
        self.eval_track = eval_track if eval_track in {"track-a", "track-b", "track-c"} else None
        self.project_root = project_root or Path(__file__).resolve().parents[2]

        self._process: subprocess.Popen[str] | None = None
        self._sequence = 0
        self._stream = str(uuid.uuid4())
        self._http = requests.Session()
        self._http.trust_env = False
        self._last_rgb: np.ndarray | None = None
        self._last_rgb_jpeg: bytes | None = None
        self._last_info: dict[str, Any] = {}
        self._last_visual_meta: dict[str, Any] = {}
        self.district_map: dict[str, Any] | None = None
        self.guidance_hint: str | None = None
        self._public_map_base: np.ndarray | None = None
        self._public_map_tf: tuple[float, float, float] | None = None  # (x_min, z_min, px_per_m)
        self._step_dt = 0.05 * self.ticks

        # Derive nominal LiDAR geometry from configured sensor suite
        lidar_cfg = next((s for s in self.sensors if s.get("type") == "lidar"), None)
        rgb_cfg = next((s for s in self.sensors if s.get("type") == "rgb"), None)
        self._cfg_lidar_fov_rad = math.radians(float(lidar_cfg.get("fov", 240))) if lidar_cfg else math.radians(240.0)
        self._cfg_lidar_range = float(lidar_cfg.get("range", 35.0)) if lidar_cfg else 35.0
        self._cfg_lidar_rays = int(lidar_cfg.get("rays", 361)) if lidar_cfg else 361
        self._cfg_lidar_fwd = float(lidar_cfg.get("forward", ROBOT_SPECS[robot]["length"] * 0.46)) if lidar_cfg else 0.368
        self._cfg_rgb_fov = float(rgb_cfg.get("fov", 86.0)) if rgb_cfg else 86.0
        self._has_depth = any(s.get("type") == "depth" for s in self.sensors)

    def _ensure_worker(self) -> subprocess.Popen[str]:
        if self._process is None or self._process.poll() is not None:
            worker_path = self.project_root / "tools" / "social" / "worker.mjs"
            self._process = subprocess.Popen(
                ["node", str(worker_path)],
                cwd=self.project_root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        return self._process

    def _rpc(self, command: str, **payload: Any) -> dict[str, Any]:
        proc = self._ensure_worker()
        self._sequence += 1
        req = {"id": self._sequence, "command": command, **payload}
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(req, allow_nan=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("CityNav worker process exited unexpectedly")
        res = json.loads(line)
        if res.get("id") != self._sequence or "error" in res:
            raise RuntimeError(res.get("error", "Invalid CityNav worker response"))
        return res

    def _prepare_public_map_base(self) -> None:
        """Pre-render a zero-GT static OSM-style public BEV map canvas for Track B (Map-Conditioned).

        Strictly includes ONLY static public map layers (buildings, roads, walkways, water, plazas,
        broad navigation corridor ribbon, destination pin). NEVER includes dynamic actors, signal
        states, or temporary work-zone GT!
        """
        dm = self.district_map
        self._public_map_base = None
        self._public_map_tf = None
        if not dm or dm.get("evalTrack") != "track-b":
            return
        rpts = dm.get("policyRoute") or []
        if len(rpts) < 2:
            return
        xs = [float(p[0]) for p in rpts]
        zs = [float(p[1]) for p in rpts]
        pad = 26.0
        x0, x1 = min(xs) - pad, max(xs) + pad
        z0, z1 = min(zs) - pad, max(zs) + pad
        span = max(40.0, x1 - x0, z1 - z0)
        cx, cz = 0.5 * (x0 + x1), 0.5 * (z0 + z1)
        x_min, z_min = cx - 0.5 * span, cz - 0.5 * span
        size = 256
        ppm = size / span
        img = np.full((size, size, 3), (15, 23, 42), dtype=np.uint8)

        def _px(wx: float, wz: float) -> tuple[int, int]:
            return int(round((wx - x_min) * ppm)), int(round((wz - z_min) * ppm))

        def _draw_shapes(items: list[dict[str, Any]], color: tuple[int, int, int]) -> None:
            for item in items:
                if "p" in item and len(item["p"]) >= 3:
                    pts = np.array([_px(p[0], p[1]) for p in item["p"]], dtype=np.int32)
                    cv2.fillPoly(img, [pts], color)
                elif "b" in item and len(item["b"]) == 4:
                    bx1, bz1, bx2, bz2 = item["b"]
                    cv2.rectangle(img, _px(bx1, bz1), _px(bx2, bz2), color, -1)

        _draw_shapes(dm.get("water", []), (22, 78, 120))
        for pl in dm.get("plazas", []):
            if len(pl) == 4:
                cv2.rectangle(img, _px(pl[0], pl[1]), _px(pl[2], pl[3]), (42, 54, 72), -1)
        _draw_shapes(dm.get("walkways", []), (60, 74, 96))
        for sw in dm.get("sidewalks", []):
            if len(sw) >= 3:
                pts = np.array([_px(p[0], p[1]) for p in sw], dtype=np.int32)
                cv2.fillPoly(img, [pts], (60, 74, 96))
        _draw_shapes(dm.get("roads", []), (30, 41, 59))
        _draw_shapes(dm.get("buildings", []), (71, 85, 105))
        # Broad translucent blue navigation corridor ribbon (mobile map style)
        poly = np.array([_px(p[0], p[1]) for p in rpts], dtype=np.int32)
        corr_px = max(6, int(round(float(dm.get("corridorWidthM", 6.5)) * ppm)))
        overlay = img.copy()
        cv2.polylines(overlay, [poly], False, (56, 189, 248), corr_px, cv2.LINE_AA)
        cv2.addWeighted(overlay, 0.38, img, 0.62, 0.0, img)
        cv2.polylines(img, [poly], False, (125, 211, 252), 2, cv2.LINE_AA)
        # Destination pin
        gx, gz = _px(rpts[-1][0], rpts[-1][1])
        cv2.circle(img, (gx, gz), 5, (244, 63, 94), -1, cv2.LINE_AA)
        cv2.circle(img, (gx, gz), 6, (255, 255, 255), 1, cv2.LINE_AA)
        self._public_map_base = img
        self._public_map_tf = (x_min, z_min, ppm)

    def _render_public_map_tile(self, gps_valid: bool, gps_pos: np.ndarray, gps_heading: float | None) -> np.ndarray | None:
        if self._public_map_base is None or self._public_map_tf is None:
            return None
        img = self._public_map_base.copy()
        if gps_valid:
            x_min, z_min, ppm = self._public_map_tf
            ex = int(round((float(gps_pos[0]) - x_min) * ppm))
            ez = int(round((float(gps_pos[2]) - z_min) * ppm))
            if 0 <= ex < img.shape[1] and 0 <= ez < img.shape[0]:
                if gps_heading is not None:
                    hx = int(round(ex + math.sin(gps_heading) * 11.0))
                    hz = int(round(ez - math.cos(gps_heading) * 11.0))
                    cv2.arrowedLine(img, (ex, ez), (hx, hz), (56, 189, 248), 2, cv2.LINE_AA, tipLength=0.45)
                cv2.circle(img, (ex, ez), 4, (14, 165, 233), -1, cv2.LINE_AA)
                cv2.circle(img, (ex, ez), 5, (255, 255, 255), 1, cv2.LINE_AA)
        return img

    def _build_bundle(self, result: dict[str, Any], *, render: bool = True) -> RawSensorBundle:
        obs_msg = result["observation"]
        mission = obs_msg["mission"]
        sim_time = float(obs_msg["time"])
        step_dt = float(result["info"].get("stepSeconds", 0.05)) * self.ticks
        self._step_dt = step_dt

        route = np.asarray(mission["route"], dtype=np.float32).reshape(-1, 2)
        raw_cps = mission.get("checkpoints") or []
        checkpoints = (
            np.asarray(raw_cps, dtype=np.float32).reshape(-1, 2)
            if len(raw_cps) > 0
            else np.zeros((0, 2), dtype=np.float32)
        )
        next_cp = int(mission.get("nextCheckpoint", 0))

        # Parse physical sensors strictly from observePolicy payload
        lidar_valid = False
        lidar_ranges = np.full(self._cfg_lidar_rays, self._cfg_lidar_range, dtype=np.float32)
        lidar_angle_min = -self._cfg_lidar_fov_rad * 0.5
        lidar_angle_step = self._cfg_lidar_fov_rad / max(1, self._cfg_lidar_rays - 1)
        lidar_max_range = self._cfg_lidar_range
        lidar_sample_time = sim_time

        imu_valid = False
        imu_ang_vel = np.zeros(3, dtype=np.float32)
        imu_spec_force = np.array([0.0, 9.81, 0.0], dtype=np.float32)
        imu_sample_time = sim_time

        gps_valid = False
        gps_pos = np.zeros(3, dtype=np.float32)
        gps_sample_time = sim_time
        gps_exact = False
        gps_heading: float | None = None
        gps_speed: float | None = None

        for m in obs_msg.get("sensors", []):
            if not m.get("available"):
                continue
            stype = m.get("type")
            if stype == "lidar":
                ranges = np.asarray(m["ranges"], dtype=np.float32)
                lidar_valid = True
                lidar_ranges = ranges
                lidar_max_range = float(m.get("maxRange", self._cfg_lidar_range))
                lidar_angle_min = float(m.get("angleMin", -self._cfg_lidar_fov_rad * 0.5))
                lidar_angle_step = float(
                    m.get("angleStep", self._cfg_lidar_fov_rad / max(1, len(ranges) - 1))
                )
                lidar_sample_time = float(m.get("sampleTime", sim_time))
            elif stype == "imu":
                imu_valid = True
                imu_ang_vel = np.asarray(m["angularVelocity"], dtype=np.float32)
                imu_spec_force = np.asarray(m["specificForce"], dtype=np.float32)
                imu_sample_time = float(m.get("sampleTime", sim_time))
            elif stype == "gps" and m.get("fix") and m.get("localPosition") is not None:
                gps_valid = True
                gps_pos = np.asarray(m["localPosition"], dtype=np.float32)
                gps_sample_time = float(m.get("sampleTime", sim_time))
                gps_exact = bool(m.get("exact", False))
                if m.get("heading") is not None:
                    gps_heading = float(m["heading"])
                if m.get("speed") is not None:
                    gps_speed = float(m["speed"])

        rgb: np.ndarray | None = None
        depth: np.ndarray | None = None

        if self.endpoint and render:
            key = str(uuid.uuid4())
            use_native = (self.method in {"city-native", "city-ue"}) and self.native_sensors
            photo_payload = {
                **result["visual"],
                "key": key,
                "stream": self._stream,
                "method": self.method,
                "imageFormat": "jpeg",
            }
            if use_native:
                photo_payload["nativeSensors"] = True
            if self.presentation is not None:
                photo_payload["presentation"] = self.presentation
            resp = self._http.post(
                f"{self.endpoint}/eden/photo/frame",
                json=photo_payload,
                headers={"Accept": MEDIA_TYPE} if use_native else None,
                timeout=900,
            )
            resp.raise_for_status()
            if (
                resp.headers.get("X-CityNav-Frame") != key
                or resp.headers.get("X-CityNav-Tick") != str(result["info"]["simTick"])
            ):
                raise RuntimeError("Rendered observation tick mismatch")
            lighting = resp.headers.get("X-CityNav-Presentation")
            if self.presentation is not None and lighting != self.presentation:
                raise RuntimeError("Renderer did not apply the requested lighting")
            if lighting:
                result["info"]["presentation"] = lighting
            image = resp.content
            content_type = resp.headers.get("Content-Type", "").split(";", 1)[0]
            native = None
            if content_type == MEDIA_TYPE:
                image, content_type, native, depth_bytes = unpack_frame(image)
                if self._has_depth:
                    depth = np.frombuffer(depth_bytes, dtype="<f4").reshape(native["height"], native["width"])
            self._last_rgb_jpeg = image if content_type == "image/jpeg" else None
            arr = np.frombuffer(image, dtype=np.uint8)
            bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if bgr is not None:
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            else:
                rgb = np.asarray(Image.open(BytesIO(image)).convert("RGB"), dtype=np.uint8)
            self._last_rgb = rgb

            if native is None and use_native and resp.headers.get("X-CityNav-Native-Sensors") == "1":
                sresp = self._http.get(f"{self.endpoint}/eden/photo/sensors/{key}", timeout=30)
                sresp.raise_for_status()
                native = sresp.json()
            if use_native and native is None:
                raise RuntimeError("Renderer did not return the requested native sensors")
            if native is not None:
                if native.get("sampleTick") != result["info"]["simTick"]:
                    raise RuntimeError("Native sensor sampleTick does not match RGB tick")
                if "lidar" in native and native["lidar"] is not None:
                    nlidar = native["lidar"]
                    if nlidar.get("sampleTick") != native["sampleTick"] or nlidar.get("frame") != native.get("frame"):
                        raise RuntimeError("Native lidar frame does not match RGB-D")
                    lidar_ranges = np.asarray(nlidar["ranges"], dtype=np.float32)
                    lidar_max_range = float(nlidar.get("maxRange", self._cfg_lidar_range))
                    lidar_angle_min = float(nlidar.get("angleMin", -self._cfg_lidar_fov_rad * 0.5))
                    lidar_angle_step = float(
                        nlidar.get("angleStep", self._cfg_lidar_fov_rad / max(1, len(lidar_ranges) - 1))
                    )
                    lidar_valid = True
                    lidar_sample_time = sim_time
                if self._has_depth and "depthMeters" in native and native["depthMeters"] is not None:
                    dh = int(native.get("height", 144))
                    dw = int(native.get("width", 256))
                    depth = np.asarray(native["depthMeters"], dtype=np.float32).reshape(dh, dw)
                result["info"]["nativeSensorFrame"] = native.get("frame")
                result["info"]["synchronousNative"] = True
        elif self.endpoint and not render:
            # Fast sub-tick physics advance (no CARLA render); retain last RGB for optional display/video
            rgb = self._last_rgb

        self._last_info = result["info"]
        self.guidance_hint = mission.get("guidanceHint")
        g_level = str(mission.get("guidanceLevel", "precise"))
        eval_track = str(
            mission.get("evalTrack")
            or ("track-a" if g_level == "waypoint-only" else "track-b" if g_level == "coarse" else "track-c")
        )
        raw_macro = mission.get("macroWaypoints") or mission.get("route", [[0.0, 0.0]])
        macro_wps = np.asarray(raw_macro, dtype=np.float32).reshape(-1, 2)
        public_map_rgb = (
            self._render_public_map_tile(gps_valid, gps_pos, gps_heading)
            if eval_track == "track-b"
            else None
        )
        return RawSensorBundle(
            sim_time=sim_time,
            step_dt=step_dt,
            robot_id=self.robot,
            episode_id=str(mission.get("episodeId", self.episode)),
            route=route,
            checkpoints=checkpoints,
            next_checkpoint=next_cp,
            lidar_valid=lidar_valid,
            lidar_ranges=lidar_ranges,
            lidar_angle_min=lidar_angle_min,
            lidar_angle_step=lidar_angle_step,
            lidar_max_range=lidar_max_range,
            lidar_sample_time=lidar_sample_time,
            lidar_forward_offset=self._cfg_lidar_fwd,
            imu_valid=imu_valid,
            imu_ang_vel=imu_ang_vel,
            imu_spec_force=imu_spec_force,
            imu_sample_time=imu_sample_time,
            gps_valid=gps_valid,
            gps_pos=gps_pos,
            gps_sample_time=gps_sample_time,
            gps_exact=gps_exact,
            gps_heading=gps_heading,
            gps_speed=gps_speed,
            rgb=rgb,
            depth=depth,
            rgb_fov_deg=self._cfg_rgb_fov,
            eval_track=eval_track,
            guidance_level=g_level,
            corridor_width_m=float(mission.get("corridorWidthM", 1.8)),
            macro_waypoints=macro_wps,
            guidance_hint=str(self.guidance_hint or ""),
            public_map_rgb=public_map_rgb,
        )

    def reset(
        self,
        *,
        episode: str | None = None,
        robot: str | None = None,
        seed: int | None = None,
        domain: str | None = None,
        method: str | None = None,
        eval_track: str | None = None,
    ) -> tuple[RawSensorBundle, dict[str, Any]]:
        if episode is not None:
            self.episode = episode
        if robot is not None:
            self.robot = robot
        if eval_track is not None:
            self.eval_track = eval_track if eval_track in {"track-a", "track-b", "track-c"} else None
        if method is not None:
            self.method = method
        else:
            self.method = "city-native" if self.episode.startswith("native-") else "city-ue"

        cfg: dict[str, Any] = {
            "episodeId": self.episode,
            "robotId": self.robot,
            "sensors": self.sensors,
            "terminateOnCritical": self.terminate_on_critical,
        }
        if seed is not None:
            cfg["seed"] = int(seed)
        if domain is not None:
            cfg["domain"] = domain
        if self.eval_track is not None:
            cfg["evalTrack"] = self.eval_track
        if self.endpoint and self.method == "city-native" and self.native_sensors:
            cfg["synchronousNative"] = True

        self._stream = str(uuid.uuid4())
        self._last_rgb = None
        self._last_rgb_jpeg = None
        result = self._rpc("reset", config=cfg, includeVisual=bool(self.endpoint))
        self.district_map = result["info"].pop("districtMap", None)
        self._prepare_public_map_base()
        bundle = self._build_bundle(result)
        return bundle, result["info"]

    def step(
        self,
        throttle: float,
        turn: float,
        brake: bool,
        *,
        render: bool = True,
        ticks: int | None = None,
    ) -> tuple[RawSensorBundle, float, bool, bool, dict[str, Any]]:
        action = {
            "throttle": float(np.clip(throttle, -1.0, 1.0)),
            "turn": float(np.clip(turn, -1.0, 1.0)),
            "brake": bool(brake),
        }
        step_ticks = self.ticks if ticks is None else max(1, int(ticks))
        result = self._rpc("step", action=action, ticks=step_ticks, includeVisual=bool(self.endpoint and render))
        bundle = self._build_bundle(result, render=render)
        return (
            bundle,
            float(result["reward"]),
            bool(result["terminated"]),
            bool(result["truncated"]),
            result["info"],
        )

    @property
    def last_rgb(self) -> np.ndarray | None:
        return None if self._last_rgb is None else self._last_rgb.copy()

    @property
    def last_rgb_jpeg(self) -> bytes | None:
        return self._last_rgb_jpeg

    def close(self) -> None:
        if self._process is not None:
            try:
                if self._process.stdin:
                    self._process.stdin.write('{"command":"close"}\n')
                    self._process.stdin.flush()
                self._process.wait(timeout=3)
            except Exception:
                self._process.kill()
                self._process.wait()
            finally:
                if self._process.stdin:
                    self._process.stdin.close()
                if self._process.stdout:
                    self._process.stdout.close()
                self._process = None
        self._http.close()

    def __enter__(self) -> "CityNavPhysicalAdapter":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
