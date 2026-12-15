"""aiohttp + WebSocket Interactive Web Testing Studio for AL_Walker CoaP.

Streams synchronized UE5 RGB/Depth camera frames + real-time pure-sensor BEV
vector field, RK4 streamline, LiDAR hits, tracked dynamic agents, emergent
social group hulls, live active Python skill source code, Safety Shield state,
Rare-VLM intervention metrics, and CityNav social evaluation metrics.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
from uuid import uuid4

from aiohttp import web
import cv2
import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nav_cap import COAP_NAME, COAP_VERSION
from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter, DEFAULT_SENSOR_SUITE
from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent
from nav_cap.harness.sandbox import SandboxError
from nav_cap.perception.open_vocab_vision import OpenVocabVisionSkill
from nav_cap.skills.base import SkillRecord
from nav_cap.web.methods import COAP_MODES, METHODS, RUNTIME, catalog, evidence, installed


STATIC_DIR = Path(__file__).resolve().parent / "static"
STUDIO_RUNS = RUNTIME / "studio-runs"
AUX_VLM_URL = os.environ.get("COAP_AUX_VLM_URL", "http://127.0.0.1:8878/v1").rstrip("/")
AUX_VLM_MODEL = os.environ.get("COAP_AUX_VLM_MODEL", "gpt-roam-qwen")
BASELINE_DEVICE = os.environ.get("COAP_BASELINE_DEVICE", "cuda:2")


class BaselineProcess:
    def __init__(self, mode: str):
        env = os.environ.copy()
        paths = [str(RUNTIME / "python")]
        if mode == "navgpt3-vla":
            paths.insert(0, str(RUNTIME / "navgpt3-python"))
        elif mode == "roam":
            paths[:0] = [str(RUNTIME / "roam-python"), str(RUNTIME / "src/ROAM/vlm_nav")]
            # Upstream SAN selects cuda:0 internally. Expose only the configured GPU to its worker.
            if BASELINE_DEVICE == "cpu":
                env["CUDA_VISIBLE_DEVICES"] = ""
            elif (gpu := re.fullmatch(r"cuda:(\d+)", BASELINE_DEVICE)):
                visible = env.get("CUDA_VISIBLE_DEVICES")
                if visible is None:
                    env["CUDA_VISIBLE_DEVICES"] = gpu[1]
                else:
                    devices = visible.split(",")
                    index = int(gpu[1])
                    env["CUDA_VISIBLE_DEVICES"] = devices[index] if index < len(devices) else ""
            env["OPENAI_BASE_URL"] = AUX_VLM_URL
            env["OPENAI_API_KEY"] = os.environ.get("ROAM_VLM_API_KEY", "citynav-local")
            env["WANDB_MODE"] = "disabled"
            env.pop("ALL_PROXY", None)
            env.pop("all_proxy", None)
        env.update(PYTHONPATH=os.pathsep.join([*paths, env.get("PYTHONPATH", "")]),
                   OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MPLBACKEND="Agg")
        self.mode = mode
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self.process = subprocess.Popen([sys.executable, "-m", "nav_cap.web.baseline_worker"],
                                        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE,
                                        env=env, text=True, encoding="utf-8", bufsize=1)
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()

    def _drain_stderr(self):
        try:
            assert self.process.stderr is not None
            for raw in self.process.stderr:
                line = raw.rstrip()
                if line:
                    self._stderr_tail.append(line)
                sys.stderr.write(raw)
                sys.stderr.flush()
        except Exception:
            pass

    def _stderr_hint(self) -> str:
        for line in reversed(self._stderr_tail):
            if any(k in line for k in ("Error", "Exception", "CUDA", "OOM", "refused", "RuntimeError", "ValueError", "AssertionError")):
                return line[:220]
        return self._stderr_tail[-1][:220] if self._stderr_tail else ""

    def call(self, command, on_progress=None, **payload):
        if self.process.poll() is not None:
            hint = self._stderr_hint()
            raise RuntimeError(f"策略进程已退出 ({self.mode})" + (f"：{hint}" if hint else "，请核对模型环境及显存"))
        self.process.stdin.write(json.dumps({"command": command, **payload}, ensure_ascii=False) + "\n")
        self.process.stdin.flush()
        while True:
            line = self.process.stdout.readline()
            if not line:
                time.sleep(0.05)
                hint = self._stderr_hint()
                raise RuntimeError(f"策略进程异常退出 ({self.mode})" + (f"：{hint}" if hint else "，请核对模型环境及显存"))
            frame = json.loads(line)
            if frame.get("type") == "progress":
                if on_progress is not None:
                    on_progress(frame)
                continue
            if frame["type"] == "error":
                raise RuntimeError(frame["message"])
            return frame

    def close(self):
        try:
            if self.process.poll() is None:
                self.process.stdin.write('{"command":"close"}\n')
                self.process.stdin.flush()
                self.process.wait(timeout=6)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        finally:
            for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass


def _encode_rgb_b64(rgb: np.ndarray | None, max_w: int = 720, quality: int = 78) -> str | None:
    if rgb is None:
        return None
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    if w > max_w:
        new_h = int(round(h * (max_w / w)))
        bgr = cv2.resize(bgr, (max_w, new_h), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        return None
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _encode_depth_b64(depth: np.ndarray | None) -> str | None:
    if depth is None or depth.size == 0:
        return None
    d = np.nan_to_num(depth, nan=35.0, posinf=35.0, neginf=0.0)
    norm = np.clip(1.0 - np.log1p(np.clip(d, 0.0, 30.0)) / np.log1p(30.0), 0.0, 1.0)
    # Cyan/amber tactical depth colormap (BGR for cv2.imencode)
    r = np.clip(norm * 1.9 - 0.5, 0.0, 1.0) * 255.0
    g = np.clip(1.0 - np.abs(norm - 0.55) * 2.0, 0.0, 1.0) * 235.0
    b = np.clip(1.2 - norm * 1.3, 0.0, 1.0) * 255.0
    bgr = np.stack([b, g, r], axis=-1).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
    if not ok:
        return None
    return base64.b64encode(buf.tobytes()).decode("ascii")


class LiveNavSession:
    """Manages one interactive rendered episode session for a WebSocket client."""

    def __init__(
        self,
        *,
        render_endpoint: str | None,
        vlm_url: str,
        vlm_model: str,
        registry_path: str | None = None,
    ) -> None:
        self.render_endpoint = render_endpoint
        self.vlm_url = vlm_url
        self.vlm_model = vlm_model
        self.registry_path = registry_path

        self.episode_id = "native-01-s01"
        self.robot_id = "go2"
        self.mode = "code-only"
        self.ticks = 2
        self.seed = 1729
        self.use_render = bool(render_endpoint)

        self.agent = CodeOnlyPolicyAgent(
            mode=self.mode,
            registry_path=self.registry_path,
            vlm_base_url=self.vlm_url,
            vlm_model=self.vlm_model,
        )
        # Interactive Web Studio always runs Grounding-DINO asynchronously on GPU 1
        # overlapped with UE5 rendering on GPU 0 so main control loop never spikes!
        self.agent.perception.vision_skill.async_mode = True

        self.env: CityNavPhysicalAdapter | None = None
        self.obs = None
        self.info: dict[str, Any] = {}
        self.running = False
        self.done = False
        self.step_idx = 0
        self.trail: list[list[float]] = []
        self.last_rgb_b64: str | None = None
        self.last_depth_b64: str | None = None
        self.view_images: tuple | None = None
        self.show_depth = True
        self.show_arrows = True
        self.fast = False
        self.clock_mode = "step-locked"
        self.exact_pose = True
        self.terminate_on_critical = False
        self.eval_track = "auto"
        self.options: dict[str, Any] = {}
        self.baseline: BaselineProcess | None = None
        self.last_frame: dict[str, Any] | None = None
        self._ema_step_ms = 80.0
        self._last_step_ms = 0.0
        self._last_action = None
        self._last_delay_ms = 0.0
        self._last_delay_ticks = 0
        self._delay_ticks_total = 0
        self._wall_start = time.perf_counter()
        self._policy_total_ms = 0.0
        self._env_total_ms = 0.0
        self.lock = asyncio.Lock()

    @staticmethod
    def _rgb_to_b64(jpeg_bytes: bytes | None, rgb: np.ndarray | None) -> str | None:
        # Fast C++ OpenCV turbo-JPEG resize (720w, q=78 -> ~1.8ms & ~40KB vs 180KB raw q=92)
        # Keeps SSH-tunnel / remote WebSocket streaming ultra-responsive with zero bandwidth stutter!
        if rgb is not None:
            return _encode_rgb_b64(rgb, max_w=720, quality=78)
        if jpeg_bytes:
            return base64.b64encode(jpeg_bytes).decode("ascii")
        return None

    def _open_env_sync(self, on_progress=None) -> dict[str, Any]:
        t0 = time.perf_counter()
        self.running = False
        self.last_frame = None
        self.view_images = None
        if self.env is not None:
            self.env.close()
            self.env = None
        ep_endpoint = self.render_endpoint if self.use_render else None
        if self.mode not in COAP_MODES:
            method = METHODS[self.mode]
            if not installed(method):
                raise RuntimeError(method.scope or "请先安装此策略的权重")
            if method.rgb and not ep_endpoint:
                raise ValueError("当前方法需要开启渲染")
            if self.mode == "x-navdp" and self.robot_id not in {"go2", "g1"}:
                raise ValueError("X-NavDP 支持 Go2 / G1")
            if self.baseline and (self.baseline.mode != self.mode or self.mode == "navharness"):
                self.baseline.close()
                self.baseline = None
            if self.baseline is None:
                if on_progress:
                    on_progress({"type": "progress", "phase": "spawn", "message": f"正在启动 {method.name} 独立推理进程 ({BASELINE_DEVICE})…"})
                self.baseline = BaselineProcess(self.mode)
            try:
                frame = self.baseline.call(
                    "load", on_progress=on_progress,
                    mode=self.mode, episode_id=self.episode_id, robot_id=self.robot_id, seed=self.seed,
                    ticks=self.ticks, endpoint=ep_endpoint, show_depth=self.show_depth, directory=str(STUDIO_RUNS / uuid4().hex),
                    device=BASELINE_DEVICE, vlm_url=AUX_VLM_URL,
                    vlm_model=AUX_VLM_MODEL, **self.options)
            except Exception:
                # If worker crashed during load, drop the dead handle so next retry starts clean
                if self.baseline is not None and self.baseline.process.poll() is not None:
                    self.baseline.close()
                    self.baseline = None
                raise
            frame["load_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
            return self._save_frame(frame)
        if self.baseline:
            self.baseline.close()
            self.baseline = None
        if on_progress:
            on_progress({"type": "progress", "phase": "env", "message": f"正在连接仿真器并加载场景 {self.episode_id} ({self.robot_id})…"})
        method = "city-native" if self.episode_id.startswith("native-") else "city-ue"
        sensors = [dict(s) for s in DEFAULT_SENSOR_SUITE]
        if not self.exact_pose:
            for s in sensors:
                if s.get("type") in {"gps", "imu"}:
                    s.pop("exact", None)
        self.env = CityNavPhysicalAdapter(
            episode=self.episode_id,
            robot=self.robot_id,
            endpoint=ep_endpoint,
            method=method,
            ticks=self.ticks,
            sensors=sensors,
            terminate_on_critical=self.terminate_on_critical,
            eval_track=None if self.eval_track == "auto" else self.eval_track,
        )
        self.agent.reset()
        self.agent.set_mode(self.mode)
        self.obs, self.info = self.env.reset(seed=self.seed)
        self.step_idx = 0
        self.done = False
        self.running = False
        self.trail = []
        self._ema_step_ms = 80.0
        self._last_step_ms = 0.0
        self._last_action = None
        self._last_delay_ms = 0.0
        self._last_delay_ticks = 0
        self._delay_ticks_total = 0
        self._wall_start = time.perf_counter()
        self._policy_total_ms = 0.0
        self._env_total_ms = 0.0
        if on_progress:
            on_progress({"type": "progress", "phase": "frame", "message": "场景已就绪，正在执行首帧纯传感器感知…"})
        # Run 1 perception pass at t=0 so initial BEV/RGB displays immediately
        self.agent.act(self.obs, blocking_vlm=False)
        tele = self.agent.telemetry(include_arrows=self.show_arrows)
        ego = tele.get("ego", {})
        if ego:
            self.trail.append([ego["x"], ego["z"]])
        self.last_rgb_b64 = self._rgb_to_b64(self.env.last_rgb_jpeg, self.obs.rgb)
        self.last_depth_b64 = _encode_depth_b64(self.obs.depth) if self.show_depth else None
        self.view_images = (self.env.last_rgb_jpeg, self.obs.rgb, self.obs.depth)
        self._last_step_ms = (time.perf_counter() - t0) * 1000.0
        frame = self._pack_frame(tele)
        frame["load_ms"] = round(self._last_step_ms, 1)
        return self._save_frame(frame)

    def _save_frame(self, frame: dict[str, Any]) -> dict[str, Any]:
        self.done = bool(frame.get("done"))
        if self.done:
            self.running = False
        frame["running"] = self.running
        self.last_frame = frame
        return frame

    def _step_sync(self, *, preview=True, batch=1) -> dict[str, Any]:
        if self.done and self.last_frame:
            return self.last_frame
        if self.baseline is not None and self.last_frame is not None:
            return self._save_frame(self.baseline.call("advance", preview=preview, batch=batch,
                                                       show_depth=self.show_depth))
        if self.env is None or self.obs is None:
            return self._open_env_sync()
        if self.done:
            return self._pack_frame(self.agent.telemetry(include_arrows=self.show_arrows))

        t0 = time.perf_counter()
        # Capture raw JPEG bytes & RGB/Depth from the exact same `obs` evaluated by agent.act()
        # so 2D detection boxes and BEV telemetry are 100% frame-synchronized with zero phase flicker!
        jpeg_for_frame = self.env.last_rgb_jpeg
        rgb_for_frame = self.obs.rgb
        depth_for_frame = self.obs.depth
        prev_act = self._last_action
        t_act = time.perf_counter()
        act = self.agent.act(self.obs, blocking_vlm=False)
        compute_s = time.perf_counter() - t_act
        self._policy_total_ms += compute_s * 1000.0
        tele = self.agent.telemetry(include_arrows=self.show_arrows and preview)
        self._last_delay_ticks = 0
        self._last_delay_ms = 0.0
        term = False
        trunc = False
        t_env = time.perf_counter()
        if self.clock_mode == "realtime" and compute_s > self.obs.step_dt:
            delay_ticks = min(60, max(1, int(round((compute_s - self.obs.step_dt) / 0.05))))
            self._last_delay_ticks = delay_ticks
            self._last_delay_ms = round(compute_s * 1000.0, 1)
            self._delay_ticks_total += delay_ticks
            p_thr = prev_act.throttle if prev_act is not None else 0.0
            p_trn = prev_act.turn if prev_act is not None else 0.0
            p_brk = prev_act.brake if prev_act is not None else True
            self.obs, _, term, trunc, self.info = self.env.step(
                p_thr, p_trn, p_brk, render=False, ticks=delay_ticks)
        if not (term or trunc):
            self.obs, _, term, trunc, self.info = self.env.step(act.throttle, act.turn, act.brake)
        self._env_total_ms += (time.perf_counter() - t_env) * 1000.0
        self._last_action = act
        self.step_idx += 1
        self.done = bool(term or trunc or self.info.get("status") != "running")
        if self.done:
            self.running = False

        ego = tele.get("ego", {})
        if ego:
            pt = [ego["x"], ego["z"]]
            if not self.trail or (pt[0] - self.trail[-1][0]) ** 2 + (pt[1] - self.trail[-1][1]) ** 2 > 0.04:
                self.trail.append(pt)
                if len(self.trail) > 450:
                    self.trail = self.trail[-450:]

        self.view_images = (jpeg_for_frame, rgb_for_frame, depth_for_frame)
        if preview or self.done:
            self.last_rgb_b64 = self._rgb_to_b64(jpeg_for_frame, rgb_for_frame)
            self.last_depth_b64 = _encode_depth_b64(depth_for_frame) if self.show_depth else None
        step_ms = (time.perf_counter() - t0) * 1000.0
        self._last_step_ms = step_ms
        self._ema_step_ms = 0.75 * self._ema_step_ms + 0.25 * step_ms
        frame = self._pack_frame(tele)
        frame["preview"] = preview or self.done
        if not frame["preview"]:
            frame.update(rgb_b64=None, depth_b64=None)
        return self._save_frame(frame)

    def _preview_sync(self) -> dict[str, Any] | None:
        if self.last_frame is None or self.done:
            return None
        if self.baseline is not None:
            return self._save_frame(self.baseline.call("view", show_depth=self.show_depth))
        if self.view_images is not None:
            jpeg, rgb, depth = self.view_images
            self.last_rgb_b64 = self._rgb_to_b64(jpeg, rgb)
            self.last_depth_b64 = _encode_depth_b64(depth) if self.show_depth else None
            return self._save_frame(self._pack_frame(self.agent.telemetry(include_arrows=self.show_arrows)))
        return None

    def _pack_frame(self, tele: dict[str, Any]) -> dict[str, Any]:
        events = self.info.get("events", [])
        social = self.info.get("social", {})
        crit_ev = next((e for e in reversed(events) if e.get("critical")), None)
        crit_detail = None
        if crit_ev:
            lbl = crit_ev.get("label") or crit_ev.get("code") or "严重违规"
            det = crit_ev.get("detail")
            crit_detail = f"{lbl}（{det}）" if det else lbl
        sim_t = float(tele.get("sim_time", 0.0))
        steps_n = max(1, self.step_idx)
        ep_meta = self._ep_meta.get(self.episode_id, {}) if hasattr(self, "_ep_meta") else {}
        g_level = getattr(self.obs, "guidance_level", None) or self.info.get("guidanceLevel") or ep_meta.get("guidanceLevel", "precise")
        e_track = getattr(self.obs, "eval_track", None) or ("track-a" if g_level == "waypoint-only" else "track-b" if g_level == "coarse" else "track-c")
        c_width = float(getattr(self.obs, "corridor_width_m", 0.0) or self.info.get("corridorWidthM") or ep_meta.get("corridorWidthM") or (9.0 if e_track == "track-a" else 6.5 if e_track == "track-b" else 1.8))
        g_hint = getattr(self.env, "guidance_hint", None) or self.info.get("guidanceHint") or ep_meta.get("guidanceHint")
        raw_macro = getattr(self.obs, "macro_waypoints", None)
        macro_wps = raw_macro.round(2).tolist() if raw_macro is not None and len(raw_macro) else []
        return {
            "type": "frame",
            "episode_id": self.episode_id,
            "robot_id": self.robot_id,
            "mode": self.mode,
            "ticks": self.ticks,
            "clock_mode": self.clock_mode,
            "exact_pose": self.exact_pose,
            "terminate_on_critical": self.terminate_on_critical,
            "eval_track_req": self.eval_track,
            "eval_track": e_track,
            "guidance_level": g_level,
            "corridor_width_m": c_width,
            "guidance_hint": g_hint,
            "macro_waypoints": macro_wps,
            **({"district_map": self.env.district_map} if (self.step_idx == 0 and self.env is not None and self.env.district_map) else {}),
            "rendered": self.last_rgb_b64 is not None,
            "presentation": self.info.get("presentation"),
            "running": self.running,
            "done": self.done,
            "step": self.step_idx,
            "fps": round(1000.0 / max(1.0, self._ema_step_ms), 1),
            "frame_ms": round(self._last_step_ms, 1),
            "rgb_b64": self.last_rgb_b64,
            "depth_b64": self.last_depth_b64,
            "trail": self.trail,
            "telemetry": tele,
            "timings": {
                "policy_ms": self._policy_total_ms / steps_n,
                "env_ms": self._env_total_ms / steps_n,
                "sim_rate": sim_t / max(0.001, time.perf_counter() - self._wall_start),
                "delay_ms": self._last_delay_ms,
                "delay_ticks": self._last_delay_ticks,
                "delay_ticks_total": self._delay_ticks_total,
            },
            "eval": {
                "status": self.info.get("status", "running"),
                "reason": self.info.get("reason"),
                "critical_detail": crit_detail,
                "score": round(float(self.info.get("score", 100.0)), 1),
                "events": events[-12:],
                "social": social,
                "checkpointProgress": self.info.get("checkpointProgress"),
            },
        }

    def close(self) -> None:
        if self.baseline:
            self.baseline.close()
            self.baseline = None
        if self.env is not None:
            self.env.close()
            self.env = None


class CoaPWebServer:
    def __init__(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 8790,
        render_endpoint: str | None = "http://127.0.0.1:8771",
        vlm_url: str = "http://127.0.0.1:8000/v1",
        vlm_model: str = "coap-architect",
        registry_path: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.render_endpoint = render_endpoint.rstrip("/") if render_endpoint else None
        self.vlm_url = vlm_url.rstrip("/")
        self.vlm_model = vlm_model
        self.registry_path = registry_path
        self._seed_by_episode: dict[str, int] = {}
        self._manifest_cache = self._load_episodes()

    def _load_episodes(self) -> dict[str, Any]:
        mpath = ROOT / "benchmark" / "episodes.json"
        if not mpath.exists():
            return {"train": [], "validation": [], "test": [], "meta": {"version": "", "total": 0, "splits": {}}}
        data = json.loads(mpath.read_text(encoding="utf-8"))
        eps = data.get("episodes", [])
        self._seed_by_episode = {row["id"]: row["seed"] for row in eps if "seed" in row}
        self._ep_meta_by_id = {row["id"]: row for row in eps}
        out: dict[str, list[dict[str, Any]]] = {"train": [], "validation": [], "test": []}
        for e in eps:
            sp = e.get("split", "test")
            if sp not in out:
                continue
            out[sp].append({
                "id": e["id"],
                "name": e.get("name", ""),
                "sceneId": e.get("sceneId", ""),
                "split": sp,
                "backend": e.get("backend", "native" if e["id"].startswith("native-") else "synthetic"),
                "family": e.get("family", ""),
                "familyName": e.get("familyName", ""),
                "difficulty": e.get("difficulty", "medium"),
                "guidanceLevel": e.get("guidanceLevel", "precise"),
                "evalTrack": e.get("evalTrack") or ("track-a" if e.get("guidanceLevel") == "waypoint-only" else "track-b" if e.get("guidanceLevel") == "coarse" else "track-c"),
                "clutterLevel": e.get("clutterLevel", "moderate"),
                "category": e.get("category", "standard"),
                "domain": e.get("domain", "outdoor"),
                "look": e.get("look", "daylight"),
                "kind": e.get("socialEncounter", {}).get("kind", e.get("scenario", "")),
                "crossings": [c.get("mode") for c in e.get("crossings", [])],
                "ruleTags": e.get("ruleTags", []),
                "length": round(float(e.get("length", 0.0)), 1),
            })
        return {
            **out,
            "meta": {
                "version": data.get("version", ""),
                "total": len(eps),
                "splits": {k: len(v) for k, v in out.items()},
            },
        }

    def _probe_services(self) -> dict[str, Any]:
        sess = requests.Session()
        sess.trust_env = False
        ue_ok = False
        vlm_ok = False
        vlm_models: list[str] = []
        if self.render_endpoint:
            try:
                r = sess.get(f"{self.render_endpoint}/", timeout=1.5)
                ue_ok = r.status_code < 500
            except Exception:
                ue_ok = False
        try:
            r = sess.get(f"{self.vlm_url}/models", timeout=1.5)
            if r.status_code == 200:
                vlm_ok = True
                vlm_models = [m.get("id", "") for m in r.json().get("data", [])]
        except Exception:
            vlm_ok = False
        try:
            aux_online = sess.get(f"{AUX_VLM_URL}/models", timeout=0.7).ok
        except requests.RequestException:
            aux_online = False
        sess.close()
        return {
            "render_endpoint": self.render_endpoint,
            "render_online": ue_ok,
            "vlm_url": self.vlm_url,
            "vlm_online": vlm_ok,
            "vlm_models": vlm_models,
            "aux_vlm_url": AUX_VLM_URL,
            "aux_vlm_model": AUX_VLM_MODEL,
            "aux_vlm_online": aux_online,
            "baseline_device": BASELINE_DEVICE,
        }

    async def handle_index(self, request: web.Request) -> web.Response:
        print(f"[CoaP Studio] GET / from {request.remote}", flush=True)
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return web.Response(
            text=html,
            content_type="text/html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    async def handle_episodes(self, request: web.Request) -> web.Response:
        return web.json_response(self._manifest_cache)

    async def handle_methods(self, request: web.Request) -> web.Response:
        return web.json_response(catalog())

    async def handle_evidence(self, request: web.Request) -> web.StreamResponse:
        path = evidence().get(request.match_info["method"], {}).get(request.match_info["kind"])
        if not path:
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def handle_run(self, request: web.Request) -> web.StreamResponse:
        run, filename = request.match_info["run"], request.match_info["filename"]
        if not re.fullmatch("[0-9a-f]{32}", run) or filename not in {"result.json", "trace.jsonl", "rgb.mp4", "semantic.json"}:
            raise web.HTTPNotFound()
        path = STUDIO_RUNS / run / filename
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def handle_status(self, request: web.Request) -> web.Response:
        status = await asyncio.to_thread(self._probe_services)
        status["coap_name"] = COAP_NAME
        status["coap_version"] = COAP_VERSION
        evo_path = ROOT / ".eden" / "results" / "nav_cap" / "evolution" / "evolution_report.json"
        evo = json.loads(evo_path.read_text(encoding="utf-8")) if evo_path.exists() else None
        status["evolution_report"] = evo
        return web.json_response(status)

    async def handle_skills(self, request: web.Request) -> web.Response:
        agent = CodeOnlyPolicyAgent(registry_path=self.registry_path)
        return web.json_response(
            {
                "version": agent.registry.version,
                "history": agent.registry.evolution_history,
                "skills": agent.registry.summary(),
            }
        )

    async def handle_skill_save(self, request: web.Request) -> web.Response:
        body = await request.json()
        name = str(body.get("name", "")).strip()
        source_code = str(body.get("source_code", ""))
        priority = int(body.get("priority", 50))
        category = str(body.get("category", "social"))
        description = str(body.get("description", ""))
        enabled = bool(body.get("enabled", True))

        agent = CodeOnlyPolicyAgent(registry_path=self.registry_path)
        try:
            prev = agent.registry.get(name)
            rec = SkillRecord(
                name=name,
                priority=priority,
                category=category,
                description=description or (prev.description if prev else ""),
                source_code=source_code,
                version=(prev.version + 1) if prev else 1,
                enabled=enabled,
                origin="edited",
            )
            agent.registry.register(rec, save=True)
            return web.json_response({"ok": True, "skill": rec.to_dict(), "registry_version": agent.registry.version})
        except SandboxError as exc:
            return web.json_response({"ok": False, "error": f"AST Sandbox Rejected: {exc}"}, status=400)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)

        session = LiveNavSession(
            render_endpoint=self.render_endpoint,
            vlm_url=self.vlm_url,
            vlm_model=self.vlm_model,
            registry_path=self.registry_path,
        )
        session._ep_meta = getattr(self, "_ep_meta_by_id", {})

        loop = asyncio.get_running_loop()

        async def _send_safe(payload: dict[str, Any]) -> None:
            if not ws.closed:
                await ws.send_str(
                    json.dumps(payload, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o))
                )

        def _thread_progress(payload: dict[str, Any]) -> None:
            if not ws.closed:
                asyncio.run_coroutine_threadsafe(_send_safe(payload), loop)

        async def _slow_step_notice(mode_id: str, delay_s: float = 0.65) -> None:
            await asyncio.sleep(delay_s)
            m = METHODS.get(mode_id)
            label = m.name if m else mode_id
            await _send_safe({
                "type": "progress",
                "phase": "inferring",
                "mode": mode_id,
                "message": f"{label} 正在推理下一步决策…",
            })

        async def _loop_runner() -> None:
            last_publish = 0.0
            while not ws.closed and not stopping:
                if session.running and not session.done:
                    try:
                        async with session.lock:
                            if not session.running or session.done:
                                continue
                            due = time.monotonic() - last_publish >= (0.30 if session.fast else 0.035)
                            notice = asyncio.create_task(_slow_step_notice(session.mode, 0.70))
                            try:
                                frame = await asyncio.to_thread(
                                    session._step_sync, preview=due and not session.fast, batch=12 if session.fast else 1)
                            finally:
                                notice.cancel()
                            if due or frame["done"]:
                                await _send_safe(frame)
                                last_publish = time.monotonic()
                    except Exception as exc:
                        session.running = False
                        await _send_safe({"type": "error", "message": str(exc)})
                    await asyncio.sleep(0)
                else:
                    await asyncio.sleep(0.03)

        stopping = False
        runner_task = asyncio.create_task(_loop_runner())
        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                try:
                    cmd = json.loads(msg.data)
                except ValueError:
                    await _send_safe({"type": "error", "message": "无效的会话指令"})
                    continue
                action = cmd.get("cmd")
                if action == "load":
                    session.running = False
                    mode_req = str(cmd.get("mode", session.mode))
                    ep_req = str(cmd.get("episode_id", session.episode_id))
                    m_meta = METHODS.get(mode_req)
                    await _send_safe({
                        "type": "progress",
                        "phase": "loading",
                        "mode": mode_req,
                        "episode_id": ep_req,
                        "message": f"正在准备加载 {m_meta.name if m_meta else mode_req} · {ep_req}…",
                    })
                    async with session.lock:
                        session.episode_id = ep_req
                        session.robot_id = str(cmd.get("robot_id", session.robot_id))
                        try:
                            mode = mode_req
                            if mode not in METHODS:
                                raise ValueError("未知导航方法")
                            session.mode = mode
                            if cmd.get("seed") is not None:
                                session.seed = int(cmd["seed"])
                            else:
                                session.seed = self._seed_by_episode.get(session.episode_id, 1729)
                            session.ticks = max(1, min(4, int(cmd.get("ticks", session.ticks))))
                            session.use_render = bool(cmd.get("use_render", bool(self.render_endpoint)))
                            session.fast = bool(cmd.get("fast", False))
                            session.show_depth = bool(cmd.get("show_depth", session.show_depth))
                            session.show_arrows = bool(cmd.get("show_arrows", session.show_arrows))
                            session.clock_mode = "realtime" if cmd.get("clock_mode") == "realtime" else "step-locked"
                            session.exact_pose = bool(cmd.get("exact_pose", True))
                            session.terminate_on_critical = bool(cmd.get("terminate_on_critical", False))
                            req_track = str(cmd.get("eval_track", "auto"))
                            session.eval_track = req_track if req_track in {"auto", "track-a", "track-b", "track-c"} else "auto"
                            session.options = {"instruction": str(cmd.get("instruction", ""))[:2000],
                                               "goal_images": cmd.get("goal_images", []),
                                               "shield": bool(cmd.get("shield", False)),
                                               "video": bool(cmd.get("video", False)) and session.use_render,
                                               "clock_mode": session.clock_mode,
                                               "exact_pose": session.exact_pose,
                                               "terminate_on_critical": session.terminate_on_critical,
                                               "eval_track": session.eval_track}
                            frame = await asyncio.to_thread(session._open_env_sync, _thread_progress)
                            session.running = bool(cmd.get("auto_start")) and METHODS[mode].kind == "drive"
                            frame["running"] = session.running
                            await _send_safe(frame)
                        except Exception as exc:
                            await _send_safe({"type": "error", "message": f"加载失败：{exc}"})
                elif action == "start":
                    async with session.lock:
                        try:
                            if METHODS[session.mode].kind != "drive":
                                raise ValueError("请选择可运行闭环的导航方法")
                            if session.last_frame is None:
                                await _send_safe({"type": "progress", "phase": "loading", "message": "正在初始化场景与策略…"})
                                await _send_safe(await asyncio.to_thread(session._open_env_sync, _thread_progress))
                            if not session.done:
                                session.running = True
                                await _send_safe({"type": "state", "running": True})
                        except Exception as exc:
                            await _send_safe({"type": "error", "message": str(exc)})
                elif action == "pause":
                    session.running = False
                    await _send_safe({"type": "state", "running": False})
                    if session.last_frame and session.last_frame.get("preview") is False:
                        async with session.lock:
                            try:
                                frame = await asyncio.to_thread(session._preview_sync)
                                if frame:
                                    await _send_safe(frame)
                            except Exception as exc:
                                await _send_safe({"type": "error", "message": str(exc)})
                elif action == "step":
                    session.running = False
                    m_meta = METHODS.get(session.mode)
                    await _send_safe({
                        "type": "progress",
                        "phase": "step",
                        "mode": session.mode,
                        "message": f"正在执行单步推理 ({m_meta.name if m_meta else session.mode})…",
                    })
                    async with session.lock:
                        try:
                            frame = await asyncio.to_thread(session._step_sync)
                            await _send_safe(frame)
                        except Exception as exc:
                            await _send_safe({"type": "error", "message": f"单步推理失败：{exc}"})
                elif action == "set_mode":
                    mode = cmd.get("mode", "code-only")
                    if mode in COAP_MODES and session.mode in COAP_MODES:
                        async with session.lock:
                            session.mode = mode
                            session.agent.set_mode(mode)
                            await _send_safe({"type": "state", "mode": session.mode})
                elif action == "inspect":
                    if session.mode == "roam" and session.baseline is not None and session.last_frame:
                        await _send_safe({
                            "type": "progress",
                            "phase": "inspect",
                            "mode": "roam",
                            "message": "正在启动 ROAM 语义分析（VLM 标签 + SAN 稠密地图）…",
                        })
                        async with session.lock:
                            try:
                                frame = await asyncio.to_thread(
                                    session.baseline.call, "inspect", on_progress=_thread_progress)
                                await _send_safe(session._save_frame(frame))
                            except Exception as exc:
                                await _send_safe({"type": "error", "message": f"语义检查失败：{exc}"})
                elif action == "set_view_opts":
                    if "show_depth" in cmd:
                        session.show_depth = bool(cmd["show_depth"])
                    if "show_arrows" in cmd:
                        session.show_arrows = bool(cmd["show_arrows"])
                    if "fast" in cmd:
                        session.fast = bool(cmd["fast"])
                    if "ticks" in cmd and session.baseline is None:
                        t = max(1, min(4, int(cmd["ticks"])))
                        session.ticks = t
                        if session.env is not None:
                            session.env.ticks = t
                    await _send_safe(
                        {
                            "type": "state",
                            "ticks": session.ticks,
                            "show_depth": session.show_depth,
                            "show_arrows": session.show_arrows,
                        }
                    )
                    if not session.running:
                        async with session.lock:
                            try:
                                frame = await asyncio.to_thread(session._preview_sync)
                                if frame:
                                    await _send_safe(frame)
                            except Exception as exc:
                                await _send_safe({"type": "error", "message": str(exc)})
                elif action == "set_overrides":
                    session.agent.set_field_overrides(dict(cmd.get("overrides", {})))
                elif action == "reload_skills":
                    async with session.lock:
                        session.agent.registry.load_or_init()
                    await _send_safe({"type": "skills_reloaded", "version": session.agent.registry.version})
        finally:
            stopping = True
            session.running = False
            try:
                await runner_task
            finally:
                await asyncio.to_thread(session.close)
        return ws

    def build_app(self) -> web.Application:
        @web.middleware
        async def no_cache_assets(request: web.Request, handler):
            resp = await handler(request)
            if request.path == "/" or request.path.startswith("/studio-assets/"):
                resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            return resp

        app = web.Application(middlewares=[no_cache_assets])
        app.router.add_get("/", self.handle_index)
        app.router.add_static("/studio-assets", STATIC_DIR)
        app.router.add_get("/api/episodes", self.handle_episodes)
        app.router.add_get("/api/methods", self.handle_methods)
        app.router.add_get("/api/evidence/{method}/{kind}", self.handle_evidence)
        app.router.add_get("/api/runs/{run}/{filename}", self.handle_run)
        app.router.add_get("/api/status", self.handle_status)
        app.router.add_get("/api/skills", self.handle_skills)
        app.router.add_post("/api/skill/save", self.handle_skill_save)
        app.router.add_get("/ws", self.handle_ws)
        return app

    def run(self) -> None:
        # Bind both IPv4 & IPv6 when host is 0.0.0.0 so localhost / [::1] / SSH / VS Code forwarding all work!
        bind_host: Any = self.host
        if self.host == "0.0.0.0":
            bind_host = ["0.0.0.0", "::"]
        print(
            f"[CoaP Studio] Serving http://{self.host}:{self.port}/ (dual-stack={isinstance(bind_host, list)}) "
            f"(UE5={self.render_endpoint or 'none'}, vLLM={self.vlm_url})",
            flush=True,
        )
        # Pre-warm Grounding-DINO asynchronously so the very first Load has zero 15s cold-start lag
        if os.environ.get("COAP_WEB_WARM_VISION") == "1":
            threading.Thread(
                target=lambda: OpenVocabVisionSkill({"async_mode": True}).warmup(),
                daemon=True,
                name="gdino-warmup",
            ).start()
        try:
            web.run_app(self.build_app(), host=bind_host, port=self.port, print=None)
        except OSError:
            # Fallback to single-stack if IPv6 is disabled on the host kernel
            web.run_app(self.build_app(), host=self.host, port=self.port, print=None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8771")
    parser.add_argument("--vlm-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--vlm-model", default="coap-architect")
    parser.add_argument("--registry", default=None)
    args = parser.parse_args()
    CoaPWebServer(
        host=args.host,
        port=args.port,
        render_endpoint=args.endpoint,
        vlm_url=args.vlm_url,
        vlm_model=args.vlm_model,
        registry_path=args.registry,
    ).run()


if __name__ == "__main__":
    main()
