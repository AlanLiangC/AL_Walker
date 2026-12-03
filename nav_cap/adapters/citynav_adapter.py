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
        ticks: int = 1,
        sensors: list[dict[str, Any]] | None = None,
        terminate_on_critical: bool = True,
        native_sensors: bool | None = None,
        project_root: Path | None = None,
    ) -> None:
        if robot not in ROBOT_SPECS:
            raise ValueError(f"Unknown robot '{robot}'; expected one of {list(ROBOT_SPECS)}")
        self.episode = episode
        self.robot = robot
        self.endpoint = endpoint.rstrip("/") if endpoint else None
        self.method = method or ("city-native" if episode.startswith("native-") else "city-ue")
        self.ticks = int(ticks)
        self.sensors = sensors if sensors is not None else [dict(s) for s in DEFAULT_SENSOR_SUITE]
        self.terminate_on_critical = bool(terminate_on_critical)
        # When False on city-native, CARLA captures RGB-only (~34 Hz) without Depth/3D-LiDAR overhead (~14 Hz)
        self.native_sensors = True if native_sensors is None else bool(native_sensors)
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
            resp = self._http.post(
                f"{self.endpoint}/eden/photo/frame",
                json=photo_payload,
                timeout=900,
            )
            resp.raise_for_status()
            if (
                resp.headers.get("X-CityNav-Frame") != key
                or resp.headers.get("X-CityNav-Tick") != str(result["info"]["simTick"])
            ):
                raise RuntimeError("Rendered observation tick mismatch")
            self._last_rgb_jpeg = (
                resp.content if "jpeg" in (resp.headers.get("Content-Type") or "").lower() else None
            )
            arr = np.frombuffer(resp.content, dtype=np.uint8)
            bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if bgr is not None:
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            else:
                rgb = np.asarray(Image.open(BytesIO(resp.content)).convert("RGB"), dtype=np.uint8)
            self._last_rgb = rgb

            if use_native and resp.headers.get("X-CityNav-Native-Sensors") == "1":
                sresp = self._http.get(f"{self.endpoint}/eden/photo/sensors/{key}", timeout=30)
                sresp.raise_for_status()
                native = sresp.json()
                if native.get("sampleTick") != result["info"]["simTick"]:
                    raise RuntimeError("Native sensor sampleTick does not match RGB tick")
                if "lidar" in native and native["lidar"] is not None:
                    nlidar = native["lidar"]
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
            guidance_level=str(mission.get("guidanceLevel", "precise")),
            corridor_width_m=float(mission.get("corridorWidthM", 1.8)),
        )

    def reset(
        self,
        *,
        episode: str | None = None,
        robot: str | None = None,
        seed: int | None = None,
        domain: str | None = None,
        method: str | None = None,
    ) -> tuple[RawSensorBundle, dict[str, Any]]:
        if episode is not None:
            self.episode = episode
        if robot is not None:
            self.robot = robot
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
        if self.endpoint and self.method == "city-native" and self.native_sensors:
            cfg["synchronousNative"] = True

        self._stream = str(uuid.uuid4())
        self._last_rgb = None
        self._last_rgb_jpeg = None
        result = self._rpc("reset", config=cfg)
        self.district_map = result["info"].pop("districtMap", None)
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
        result = self._rpc("step", action=action, ticks=step_ticks)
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
