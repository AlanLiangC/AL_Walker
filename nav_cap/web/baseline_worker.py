"""Isolated Studio process for an installed CityNav baseline."""
from __future__ import annotations

import base64
from collections import deque
from contextlib import ExitStack, redirect_stdout
from dataclasses import asdict
import json
import math
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image

from nav_baselines.classic import command, obstacle_points, route_target
from nav_baselines.navharness import CameraAdapter, CityNavTools, ToolDialogue, setup_bridge
from nav_baselines.navgpt3 import route_instruction
from nav_baselines.runner import RGB_ONLY_POLICIES, _policy_sample_period, build_policy, record_rgb, write_json
from nav_cap.adapters.citynav_adapter import DEFAULT_SENSOR_SUITE
from nav_cap.harness.policy_engine import load_config
from nav_cap.harness.safety_shield import SafetyShield
from nav_cap.perception.pipeline import PerceptionPipeline
from nav_cap.types import TrafficLightState, WorldState
from nav_cap.web.methods import METHODS, RUNTIME
from nav_cap.web.server import _encode_depth_b64, _encode_rgb_b64


def to_world(points, ego):
    data = np.asarray(points, dtype=float)
    sine, cosine = math.sin(ego.yaw), math.cos(ego.yaw)
    x = ego.x + data[..., 0] * sine - data[..., 1] * cosine
    z = ego.z - data[..., 0] * cosine - data[..., 1] * sine
    return np.stack((x, z), axis=-1).round(3).tolist()


class HarnessPolicy(CityNavTools):
    def __init__(self, env, directory, args):
        self.env, self.instruction = env, args.instruction
        self.markers = {}
        self.moves = deque()
        self.end_reason = None
        self.dialogue = None
        self.collision = False
        self.bridge = setup_bridge(RUNTIME, directory, directory / "memory", self.instruction)
        self.bridge._call = self.call

    def _step(self, move):
        self.moves.extend([move] * 5)
        return {"info": {"collision": self.collision}}

    def close(self):
        if self.dialogue is not None:
            self.dialogue.close()

    def act(self, world, obs):
        self.last_prediction = None
        self.world, self.obs = world, obs
        if not self.moves:
            if self.end_reason:
                return None
            if self.dialogue is None:
                self.dialogue = ToolDialogue(self.bridge, self.url, self.model)
            if self.collision:
                self.dialogue.messages.append({"role": "user", "content": "The last executed motion encountered a collision."})
            self.collision = False
            self.last_prediction = self.dialogue.turn()
            picked = self.last_prediction["request"]
            if self.moves:
                self.last_prediction["queued_ticks"] = len(self.moves)
            self.last_prediction["decision"] = picked.get("summary") or picked.get("evidence")
            if picked["tool"] == "close_task" or self.bridge._state.get("budget_exhausted"):
                self.end_reason = "tool-close" if picked["tool"] == "close_task" else "tool-budget"
        if not self.moves:
            return None
        move = self.moves.popleft()
        yaw = (0, math.pi / 3, -math.pi / 3)[move - 1]
        return command(world, 0.55 if move == 1 else 0.0, yaw)


class Episode:
    def __init__(self, emit_progress=None):
        self.resources = ExitStack()
        self.policy = None
        self.policy_key = None
        self.segmenter = None
        self.env = None
        self.directory = None
        self._emit_progress = emit_progress or (lambda phase, message: None)

    def _close_run(self):
        if self.directory is not None:
            write_json(self.directory / "result.json", {"mode": self.mode, "episode_id": self.episode_id,
                       "seed": self.seed, "ticks": self.ticks, "steps": self.steps, "done": self.done,
                       "score": self.info.get("score"), "status": self.info.get("status"), "reason": self.reason,
                       "sim_time_s": self.obs.sim_time, "wall_s": round(time.monotonic() - self.started, 3),
                       "events": self.info.get("events", []), "social": self.info.get("social", {}),
                       "mean_policy_ms": self.policy_total / max(1, self.control_calls),
                       "mean_env_ms": self.env_total / max(1, self.steps)})
            self.directory = None
        try:
            self.resources.close()
        finally:
            self.resources = ExitStack()
            self.env = None

    def close(self):
        try:
            self._close_run()
        finally:
            if self.policy is not None and hasattr(self.policy, "close"):
                self.policy.close()

    @staticmethod
    def _goal_paths(goal_images, directory):
        from io import BytesIO

        paths = []
        for index, encoded in enumerate(goal_images[:8]):
            blob = base64.b64decode(encoded, validate=True)
            if len(blob) > 512_000:
                raise ValueError("目标图超过 500 KB，请缩小后再上传")
            with Image.open(BytesIO(blob)) as image:
                if image.width * image.height > 4_000_000:
                    raise ValueError("目标图超过 400 万像素")
                image.thumbnail((640, 640))
                path = directory / f"goal-{index + 1}.jpg"
                image.convert("RGB").save(path)
                paths.append(path)
        if not paths:
            raise ValueError("请按路线顺序上传至少一张目标图")
        return paths

    def load(self, request):
        self._close_run()
        self.started = time.monotonic()
        self.mode = request["mode"]
        method = METHODS[self.mode]
        self.episode_id, self.robot_id, self.seed = request["episode_id"], request["robot_id"], request["seed"]
        self.ticks = method.ticks or request["ticks"]
        self.done, self.reason, self.steps = False, None, 0
        self.show_depth = request["show_depth"]
        self.clock_mode = str(request.get("clock_mode", "step-locked"))
        self.exact_pose = bool(request.get("exact_pose", True))
        self.terminate_on_critical = bool(request.get("terminate_on_critical", False))
        req_track = str(request.get("eval_track", "auto"))
        self.eval_track_req = req_track if req_track in {"auto", "track-a", "track-b", "track-c"} else "auto"
        self.sample_period = _policy_sample_period(self.mode)
        self.trail, self.recent = deque(maxlen=360), deque(maxlen=8)
        self.decision = {}
        self.semantic = None
        self.action = None
        self.policy_total = self.env_total = 0.0
        self.control_calls = 0
        self.delay_ticks_total = 0
        self.last_delay_ticks = 0
        self.last_delay_ms = 0.0
        self.wall_start = time.perf_counter()
        if self.exact_pose:
            sensors = [dict(s) for s in DEFAULT_SENSOR_SUITE]
        else:
            sensors = [dict(s) if s["type"] not in {"imu", "gps"} else {"id": s["id"], "type": s["type"]}
                       for s in DEFAULT_SENSOR_SUITE]
        # Only request CARLA Depth + 3D LiDAR when actually needed (Depth/LiDAR policies, shield, or depth PIP!)
        # RGB-only policies run CARLA at ~34 Hz (29ms) instead of ~14 Hz (69ms)!
        self.need_native_sensors = bool(
            method.depth
            or request.get("shield")
            or self.show_depth
            or self.mode in {"dwa", "orca", "mppi", "vlm-waypoints"}
        )
        self._emit_progress("env", f"正在连接仿真器并加载场景 {self.episode_id} ({self.robot_id})…")
        self.env = self.resources.enter_context(CameraAdapter(
            self.episode_id, self.robot_id, endpoint=request["endpoint"], ticks=self.ticks, sensors=sensors,
            terminate_on_critical=self.terminate_on_critical, native_sensors=self.need_native_sensors,
            eval_track=None if self.eval_track_req == "auto" else self.eval_track_req))
        self.obs, self.info = self.env.reset(seed=self.seed)
        if method.rgb and self.obs.rgb is None:
            raise RuntimeError("此策略需要渲染 RGB")
        if method.depth and self.obs.depth is None:
            raise RuntimeError("此策略需要渲染后端的同步深度 (RGB-D)")
        directory = Path(request["directory"])
        directory.mkdir(parents=True, exist_ok=False)
        self.run_id = directory.name
        self.trace = self.resources.enter_context((directory / "trace.jsonl").open("w", encoding="utf-8"))
        self.record = self.resources.enter_context(record_rgb(directory / "rgb.mp4", self.obs.rgb, self.ticks)) if request["video"] else None
        if self.record:
            self.record(self.obs.rgb)
        self.directory = directory
        args = SimpleNamespace(policy=self.mode, runtime=RUNTIME, device=request["device"], robot=self.robot_id,
                               vlm_url=request["vlm_url"], vlm_model=request["vlm_model"], goal_image=[],
                               instruction=request["instruction"] or route_instruction(
                                   self.obs.route, macro_waypoints=self.obs.macro_waypoints, eval_track=self.obs.eval_track))
        if method.group == "图像目标":
            args.goal_image = self._goal_paths(request["goal_images"], directory)
        self.instruction = args.instruction if self.mode in {"navgpt3-vla", "navharness"} else ""
        self.tool_map = None
        params = load_config()
        params["open_vocab_vision"] = params["rare_vlm"] = {"enabled": False}
        self.perception = PerceptionPipeline(params)
        self.shield = SafetyShield(params["shield"]) if request["shield"] and method.kind == "drive" else None
        self.fast_perception = bool(
            self.exact_pose
            and self.shield is None
            and self.mode in RGB_ONLY_POLICIES | {"x-navdp", "roam"}
        )
        self.world = self._process_world(self.obs, last_action=None)
        if method.kind == "drive":
            key = (self.mode, self.robot_id, self.ticks)
            if self.policy is not None and key == self.policy_key and hasattr(self.policy, "reset_episode"):
                self._emit_progress("model", f"正在复用已加载的 {method.name} 权重并重置任务状态…")
                self.policy.reset_episode(seed=self.seed, instruction=args.instruction, obs=self.obs)
            elif self.mode == "navharness":
                self._emit_progress("model", f"正在初始化 {method.name} 工具桥与本地工作区…")
                self.policy = HarnessPolicy(self.env, directory, args)
                self.policy.url, self.policy.model = args.vlm_url, args.vlm_model
                self.policy.collision = False
            else:
                if self.policy is not None and hasattr(self.policy, "close"):
                    self.policy.close()
                self._emit_progress("model", f"正在加载 {method.name} 模型权重 ({request['device']})，首次加载约需 5–35 秒…")
                self.policy = build_policy(args, RUNTIME / "src", self.obs, self.seed)
                if self.mode == "vlm-waypoints":
                    self.policy.explain = True
            self.policy_key = key
        else:
            self.vlm_model = args.vlm_model
        self._emit_progress("frame", f"{method.name} 就绪，正在准备首帧观测…")
        return self.frame()

    def _process_world(self, obs, last_action=None):
        """Lightweight perception fast-path (~0.5ms vs ~15ms) for baselines that only read ego pose + route."""
        if not self.fast_perception:
            return self.perception.process(obs, last_action=last_action)
        ego = self.perception.state_estimator.update(obs, last_action=last_action)
        road, goal, manifold = self.perception.manifold_skill.update(ego, obs)
        ox, oz = self.perception.manifold_skill.origin_world
        return WorldState(
            sim_time=obs.sim_time,
            step_dt=obs.step_dt,
            ego=ego,
            road=road,
            traffic=TrafficLightState(state="NONE", dist_to_stop_line_m=99.0, confidence=0.0),
            goal=goal,
            agents=[],
            groups=[],
            manifold_samples=manifold,
            sdf_grid=self.perception.manifold_skill._sdf_grid,
            sdf_grad_x=self.perception.manifold_skill._sdf_gx,
            sdf_grad_z=self.perception.manifold_skill._sdf_gz,
            sdf_origin_x=ox,
            sdf_origin_z=oz,
            sdf_res_m=self.perception.manifold_skill.grid_res_m,
            raw_lidar_valid=obs.lidar_valid,
            raw_lidar_ranges=obs.lidar_ranges,
            raw_lidar_angle_min=obs.lidar_angle_min,
            raw_lidar_angle_step=obs.lidar_angle_step,
            raw_lidar_max_range=obs.lidar_max_range,
            depth_pts_fr=None,
            visual_detections=[],
            vlm_fact=None,
            diagnostics={},
        )

    def _next_step_needs_render(self, preview_final: bool) -> bool:
        """Skip redundant CARLA rendering on sub-ticks where a 1/4/5 Hz policy reuses last action."""
        if preview_final or self.record is not None or self.need_native_sensors:
            return True
        if self.sample_period <= self.obs.step_dt + 1e-6:
            return True
        next_t = self.obs.sim_time + self.obs.step_dt
        last_s = getattr(self.policy, "last_sample", None)
        next_s = getattr(self.policy, "next_sample", None)
        if last_s is not None:
            return (next_t - last_s) >= (self.sample_period - 1e-5)
        if next_s is not None:
            return (next_t + 1e-5) >= next_s
        return True

    def _tick(self, *, preview_final: bool = True):
        prev_action = self.action
        t0 = time.perf_counter()
        action = self.policy.act(self.world, self.obs)
        if action is not None and self.shield:
            action = self.shield.filter(action, self.world)
        compute_s = time.perf_counter() - t0
        ms = compute_s * 1000.0
        self.policy_total += ms
        self.control_calls += 1
        self.action = action
        prediction = getattr(self.policy, "last_prediction", None)
        if prediction:
            self.decision = {**prediction, "sim_time": self.obs.sim_time, "compute_ms": round(ms, 2)}
            for name in ("goal", "waypoint", "path", "candidates"):
                points = prediction.get(f"{name}_m")
                if points is not None:
                    self.decision[f"{name}_xz"] = to_world(points, self.world.ego)
            if "menu" in prediction:
                self.decision["menu"] = [
                    {**item, "point_xz": to_world(item["point_m"], self.world.ego)} if item.get("point_m") else item
                    for item in prediction["menu"]
                ]
            note = self.decision.get("decision")
            tool = prediction.get("request", {}).get("tool")
            if tool == "get_map":
                self.tool_map = prediction.get("map_b64")
            if tool or note:
                self.recent.appendleft({"tool": tool, "summary": note, "sim_time": self.obs.sim_time})
        # Real-time clock mode: advance world during policy inference latency with the previous command!
        self.last_delay_ticks = 0
        self.last_delay_ms = 0.0
        if self.clock_mode == "realtime" and action is not None and compute_s > self.obs.step_dt:
            delay_ticks = min(60, max(1, int(round((compute_s - self.obs.step_dt) / 0.05))))
            self.last_delay_ticks = delay_ticks
            self.last_delay_ms = round(ms, 1)
            self.delay_ticks_total += delay_ticks
            p_thr = prev_action.throttle if prev_action is not None else 0.0
            p_trn = prev_action.turn if prev_action is not None else 0.0
            p_brk = prev_action.brake if prev_action is not None else True
            self.obs, _, term_d, trunc_d, self.info = self.env.step(
                p_thr, p_trn, p_brk, render=False, ticks=delay_ticks)
            if term_d or trunc_d:
                self.done = True
                self.reason = self.info.get("reason") or self.info.get("trainingTermination")
                self.world = self._process_world(self.obs, last_action=prev_action)
                return False
        row = {"step": self.steps, "sim_time": self.obs.sim_time, "policy_ms": round(ms, 3),
               "delay_ticks": self.last_delay_ticks,
               "ego_xz": [self.world.ego.x, self.world.ego.z], "action": asdict(action) if action else None}
        if prediction:
            row["prediction"] = self.decision
        self.trace.write(json.dumps(row, ensure_ascii=False, default=float) + "\n")
        if action is None:
            self.reason = getattr(self.policy, "end_reason", None)
            self.done = bool(self.reason)
            return False
        previous_events = len(self.info.get("events", []))
        render_next = self._next_step_needs_render(preview_final=preview_final)
        t0 = time.perf_counter()
        self.obs, _, term, trunc, self.info = self.env.step(
            action.throttle, action.turn, action.brake, render=render_next)
        self.env_total += (time.perf_counter() - t0) * 1000
        self.world = self._process_world(self.obs, last_action=action)
        self.steps += 1
        self.done = term or trunc
        self.reason = self.info.get("reason") or self.info.get("trainingTermination")
        if self.mode == "navharness":
            self.policy.collision |= any(event["code"].startswith("collision")
                                         for event in self.info["events"][previous_events:])
        if self.record:
            self.record(self.obs.rgb)
        point = np.array([self.world.ego.x, self.world.ego.z])
        if not self.trail or np.linalg.norm(point - self.trail[-1]) > 0.18:
            self.trail.append(point.tolist())
        return True

    def advance(self, batch, preview, show_depth):
        if METHODS[self.mode].kind != "drive":
            raise ValueError("此入口用于语义检查")
        self.show_depth = show_depth
        # If user toggled Depth PIP on dynamically, enable native sensors on the fly
        if show_depth and not self.need_native_sensors:
            self.need_native_sensors = True
            self.env.native_sensors = True
        deadline = time.monotonic() + (0.28 if batch > 1 else 0.12)
        for i in range(batch):
            is_last = (i == batch - 1)
            if self.done or not self._tick(preview_final=(preview and is_last)) or time.monotonic() >= deadline:
                break
        frame = self.frame(preview=preview or self.done)
        if self.done:
            self._close_run()
        return frame

    def inspect(self):
        if self.mode != "roam":
            raise ValueError("当前策略没有语义检查入口")
        start = time.perf_counter()
        from nav_baselines.roam import load_agent, load_segmenter, semantic_layers

        if self.segmenter is None:
            self._emit_progress("model", "正在加载 ROAM SAN ViT-B/16 分割权重与 VLM 客户端（约 10–20 秒）…")
            self.segmenter = load_segmenter(RUNTIME)
            self.roam = load_agent(RUNTIME, self.vlm_model)
        image = Image.fromarray(self.obs.rgb)
        self._emit_progress("vlm", "正在调用本地 Qwen-VL 分析当前画面语义标签…")
        labels, raw = self.roam.analyze(image.copy(), return_response=True)
        if not labels:
            raise RuntimeError("ROAM 未返回语义标签")
        self._emit_progress("san", f"已获取 {len(labels)} 类语义标签，正在生成三层稠密语义热图…")
        names, values = semantic_layers(self.roam, self.segmenter, image, labels)
        layers = {}
        for name, value in zip(names, values):
            raster = cv2.resize(np.clip(value * 255, 0, 255).astype(np.uint8), (320, 180), interpolation=cv2.INTER_AREA)
            _, encoded = cv2.imencode(".jpg", cv2.applyColorMap(raster, cv2.COLORMAP_TURBO))
            layers[name] = base64.b64encode(encoded).decode()
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        self.semantic = {"labels": labels, "layers": layers, "response": raw.get("response", ""),
                         "sim_time": self.obs.sim_time, "compute_ms": elapsed_ms}
        write_json(self.directory / "semantic.json", {"labels": labels, "response": raw, "compute_ms": elapsed_ms})
        return self.frame()

    def frame(self, *, preview=True):
        w, obs = self.world, self.obs
        ego, road = w.ego, w.road
        tele = {"sim_time": round(obs.sim_time, 3), "step_ms": self.policy_total / max(1, self.control_calls),
                "ego": {"x": ego.x, "z": ego.z, "yaw": ego.yaw, "speed": ego.speed, "radius": ego.robot_radius,
                        "stuck_s": ego.stuck_duration_s, "traction_est": ego.traction_est},
                "road": {"center_offset_m": road.center_offset_m, "max_curvature": road.max_curvature,
                         "left_clear_m": road.left_clear_m, "right_clear_m": road.right_clear_m,
                         "next_turn_dist_m": road.next_turn_dist_m, "next_turn_angle_deg": math.degrees(road.next_turn_angle_rad),
                         "active_seg_rem_m": road.active_seg_rem_m},
                "goal": {"x": w.goal.goal_x, "z": w.goal.goal_z, "remaining_m": w.goal.remaining_route_m},
                "action": asdict(self.action) if self.action else {}, "policy": {"active_skill": METHODS[self.mode].name}}
        if preview:
            points = obstacle_points(w, obs, depth=False)
            tele["lidar_pts"] = to_world(points[::max(1, len(points) // 120)], ego)
            tele["manifold_pts"] = w.manifold_samples[::max(1, len(w.manifold_samples) // 140), :2].round(2).tolist()
            tele["agents"] = [{"id": a.track_id, "x": a.x, "z": a.z, "vx": a.vx, "vz": a.vz, "r": a.radius,
                               "type": a.agent_type, "dist_m": a.dist_m, "ttc_s": min(9.9, a.ttc_s)}
                              for a in w.agents[:16]]
        decision = {**self.decision, "instruction": self.instruction, "recent": list(self.recent)}
        if not preview:
            decision.pop("map_b64", None)
        elif self.tool_map:
            decision["map_b64"] = self.tool_map
        if "sim_time" not in decision:
            for name in ("frames", "history", "context"):
                queue = getattr(self.policy, name, None)
                if isinstance(queue, deque) and queue.maxlen and len(queue) < queue.maxlen:
                    decision["warmup"] = [len(queue), queue.maxlen]
                    break
        if METHODS[self.mode].kind == "drive" and "goal_xz" not in decision and self.mode not in {"navgpt3-vla", "gnm", "vint", "nomad"}:
            ahead = getattr(self.policy, "lookahead", None) or 3.0
            decision["goal_m"] = route_target(w, lookahead=ahead, clamp_corner=True)
            decision["goal_xz"] = to_world(decision["goal_m"], ego)
        camera = self.env.snapshot.get("camera", {})
        eye, target = camera.get("eye"), camera.get("target")
        pitch = math.atan2(target[1] - eye[1], math.hypot(target[0] - eye[0], target[2] - eye[2])) if eye and target else 0.0
        frame_ms = (self.policy_total + self.env_total) / max(1, self.steps)
        events = self.info.get("events", [])
        crit_ev = next((e for e in reversed(events) if e.get("critical")), None)
        crit_detail = None
        if crit_ev:
            lbl = crit_ev.get("label") or crit_ev.get("code") or "严重违规"
            det = crit_ev.get("detail")
            crit_detail = f"{lbl}（{det}）" if det else lbl
        dm = getattr(self.env, "district_map", None) or {}
        g_level = getattr(obs, "guidance_level", None) or dm.get("guidanceLevel", "precise")
        e_track = getattr(obs, "eval_track", None) or dm.get("evalTrack") or ("track-a" if g_level == "waypoint-only" else "track-b" if g_level == "coarse" else "track-c")
        c_width = float(getattr(obs, "corridor_width_m", 0.0) or dm.get("corridorWidthM") or (9.0 if e_track == "track-a" else 6.5 if e_track == "track-b" else 1.8))
        g_hint = getattr(self.env, "guidance_hint", None)
        raw_macro = getattr(obs, "macro_waypoints", None)
        macro_wps = raw_macro.round(2).tolist() if raw_macro is not None and len(raw_macro) else []
        return {"type": "frame", "episode_id": self.episode_id, "robot_id": self.robot_id, "mode": self.mode,
                "ticks": self.ticks, "done": self.done, "step": self.steps, "preview": preview,
                "clock_mode": self.clock_mode, "exact_pose": self.exact_pose,
                "terminate_on_critical": self.terminate_on_critical,
                "eval_track_req": self.eval_track_req,
                "eval_track": e_track,
                "guidance_level": g_level,
                "corridor_width_m": c_width,
                "guidance_hint": g_hint,
                "macro_waypoints": macro_wps,
                **({"district_map": self.env.district_map} if (self.steps == 0 and getattr(self.env, "district_map", None)) else {}),
                "fps": 1000 / max(1.0, frame_ms) if self.steps else 0.0, "frame_ms": frame_ms,
                "rendered": obs.rgb is not None, "rgb_b64": _encode_rgb_b64(obs.rgb, max_w=640) if preview else None,
                "presentation": self.info.get("presentation"),
                "depth_b64": _encode_depth_b64(obs.depth) if preview and self.show_depth else None,
                "camera": {"fov": obs.rgb_fov_deg, "pitch": pitch, "height": 0.66, "forward": 0.25,
                           "aspect": obs.rgb.shape[1] / obs.rgb.shape[0] if obs.rgb is not None else 16 / 9},
                "trail": list(self.trail) if preview else [], "telemetry": tele, "decision": decision,
                "semantic": self.semantic, "run_id": self.run_id, "record_video": self.record is not None,
                "timings": {"policy_ms": tele["step_ms"], "env_ms": self.env_total / max(1, self.steps),
                            "sim_rate": obs.sim_time / max(0.001, time.perf_counter() - self.wall_start),
                            "delay_ms": self.last_delay_ms, "delay_ticks": self.last_delay_ticks,
                            "delay_ticks_total": self.delay_ticks_total},
                "eval": {"score": self.info.get("score", 100), "status": self.info.get("status", "running"),
                         "reason": self.reason, "critical_detail": crit_detail,
                         "events": events[-12:],
                         "social": self.info.get("social", {}), "checkpointProgress": self.info.get("checkpointProgress")}}


def main():
    stream = sys.stdout

    def emit_progress(phase: str, message: str) -> None:
        print(
            json.dumps({"type": "progress", "phase": phase, "message": message}, ensure_ascii=False),
            file=stream,
            flush=True,
        )

    worker = Episode(emit_progress=emit_progress)
    with redirect_stdout(sys.stderr):
        try:
            for line in sys.stdin:
                request = json.loads(line)
                try:
                    command = request.pop("command")
                    if command == "close":
                        break
                    if command == "load":
                        result = worker.load(request)
                    elif command == "advance":
                        result = worker.advance(**request)
                    elif command == "inspect":
                        result = worker.inspect()
                    elif command == "view":
                        worker.show_depth = request["show_depth"]
                        result = worker.frame()
                    else:
                        raise ValueError("Unknown Studio worker command")
                except Exception as exc:
                    import traceback

                    traceback.print_exc()
                    result = {"type": "error", "message": str(exc)}
                print(json.dumps(result, ensure_ascii=False, default=lambda x: x.item(), allow_nan=False), file=stream, flush=True)
        finally:
            worker.close()


if __name__ == "__main__":
    main()
