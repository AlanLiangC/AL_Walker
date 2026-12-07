"""Unified Agent-as-Policy Framework for Local vLLM Models (Multimodal VLM & Text LLM).

Designed for fair, zero-GT evaluation of arbitrary local OpenAI-compatible vLLM weights
(Qwen2.5-VL-7B/32B/72B, Qwen3-VL, Qwen-3.6-35B-A3B, Qwen3-32B, DeepSeek-R1/V4, GLM-5,
Gemma-3, Kimi-K2.5, etc.) on CityNav v5 Track A / Track B / Track C.

Supports three clean Agent-as-Policy paradigms:
  1. `vlm-agent`       : Direct Multimodal Agent-as-Policy (SoM RGB + Track-B Public BEV Map
                         + structured physical state + rolling episodic memory -> JSON action/waypoint).
  2. `vlm-skill-agent` : Multimodal VLM Policy-Parameter Agent outputting high-level `FieldParams`
                         into CoaP's SmoothTrajectoryLatticePlanner (apples-to-apples ablation vs CoaP!).
  3. `llm-agent`       : Text-Only LLM Agent-as-Policy consuming zero-GT structured physical perception
                         (enables evaluating text-only reasoning LLMs like DeepSeek-R1/V4, Qwen3, GLM-5).
"""
from __future__ import annotations

import base64
from collections import deque
import json
import math
import re
import time
from typing import Any

import cv2
import numpy as np
import requests

from nav_baselines.classic import command, obstacle_points, relative, route_target, track_waypoint
from nav_cap.field.trajectory_lattice import SmoothTrajectoryLatticePlanner
from nav_cap.types import ActionCommand, FieldParams, RawSensorBundle, WorldState


_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_JSON_OBJ_RE = re.compile(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", flags=re.DOTALL)


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Robustly parse a JSON object from standard or thinking-model (<think>...</think>) output."""
    if not text:
        return None
    cleaned = _THINK_RE.sub("", text).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    matches = _JSON_OBJ_RE.findall(cleaned)
    for cand in reversed(matches):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    return None


def resolve_served_model(http: requests.Session, base_url: str, requested: str) -> str:
    """If requested is 'auto' or empty, query /v1/models on the local vLLM endpoint."""
    if requested and requested.lower() != "auto":
        return requested
    resp = http.get(base_url.rstrip("/") + "/models", timeout=15)
    resp.raise_for_status()
    data = resp.json().get("data") or []
    if not data:
        raise RuntimeError(f"No models reported by vLLM server at {base_url}")
    return str(data[0]["id"])


class VlmAgentPolicy:
    """Plug-and-play Agent-as-Policy runner for any local OpenAI-compatible vLLM model."""

    def __init__(
        self,
        url: str,
        model: str = "auto",
        *,
        mode: str = "vlm-agent",
        interval: float = 0.8,
        temperature: float = 0.1,
        max_tokens: int = 160,
        timeout_s: float = 90.0,
    ) -> None:
        if mode not in ("vlm-agent", "vlm-skill-agent", "llm-agent"):
            raise ValueError(f"Unsupported agent mode: {mode}")
        self.url = url.rstrip("/")
        self.mode = mode
        self.interval = max(0.2, float(interval))
        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)
        self.timeout_s = float(timeout_s)
        self.http = requests.Session()
        self.http.trust_env = False
        self.model = resolve_served_model(self.http, self.url, model)

        self.lattice = SmoothTrajectoryLatticePlanner() if mode == "vlm-skill-agent" else None
        self.reset()

    def reset(self) -> None:
        self._next_query_t = 0.0
        self._last_query_t = -99.0
        self._last_query_pos = (0.0, 0.0)
        self._target_world: tuple[float, float] | None = None
        self._speed_mps = 0.75
        self._rotation_rad_s = 0.0
        self._reverse_until = -1.0
        self._active_params = FieldParams()
        self._memory_note = "Episode started. Advance along clear sidewalk toward target."
        self._history: deque[str] = deque(maxlen=4)
        self.decisions: list[dict[str, Any]] = []
        self.last_prediction: dict[str, Any] | None = None
        # Cumulative cost / latency / reliability metrics for benchmark_metrics.py
        self.vlm_calls = 0
        self.parse_ok_count = 0
        self.error_count = 0
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.latencies_ms: list[float] = []
        if self.lattice is not None:
            self.lattice.reset()

    def close(self) -> None:
        self.http.close()

    @property
    def next_sample(self) -> float:
        """Next simulation timestamp requiring an RGB frame & VLM query (enables runner skip_render)."""
        return self._next_query_t

    @property
    def metadata(self) -> dict[str, Any]:
        mean_lat = float(np.mean(self.latencies_ms)) if self.latencies_ms else 0.0
        p95_lat = float(np.percentile(self.latencies_ms, 95)) if self.latencies_ms else 0.0
        return {
            "agent_mode": self.mode,
            "vlm_url": self.url,
            "vlm_model": self.model,
            "interval_s": self.interval,
            "vlm_calls": self.vlm_calls,
            "parse_ok_rate": round(self.parse_ok_count / max(1, self.vlm_calls), 4),
            "error_count": self.error_count,
            "prompt_tokens": self.total_prompt_tokens,
            "completion_tokens": self.total_completion_tokens,
            "total_tokens": self.total_prompt_tokens + self.total_completion_tokens,
            "mean_vlm_latency_ms": round(mean_lat, 1),
            "p95_vlm_latency_ms": round(p95_lat, 1),
        }

    def _build_som_overlay(
        self, world: WorldState, obs: RawSensorBundle
    ) -> tuple[bytes | None, dict[int, tuple[float, float]], dict[int, str], dict[int, tuple[float, float]]]:
        """Project LiDAR+Depth-verified Set-of-Mark navigable fan markers onto first-person RGB."""
        points = obstacle_points(world, obs)
        candidates: dict[int, tuple[float, float]] = {}
        labels: dict[int, str] = {}
        image_xy: dict[int, tuple[float, float]] = {}

        # 7 navigable azimuths spanning [-38 deg, +38 deg] (+LEFT, -RIGHT)
        angles_deg = (-38, -24, -12, 0, 12, 24, 38)
        rgb = obs.rgb
        annotated = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR) if (rgb is not None and self.mode != "llm-agent") else None
        h, w = (rgb.shape[:2] if rgb is not None else (540, 960))
        focal = w / (2.0 * math.tan(math.radians(obs.rgb_fov_deg * 0.5)))

        mark_id = 1
        for ang_deg in angles_deg:
            ang = math.radians(ang_deg)
            ray = np.asarray([math.cos(ang), math.sin(ang)], dtype=np.float64)
            if len(points):
                longit = points @ ray
                lat = points @ np.array([-ray[1], ray[0]])
                blocked = (longit > 0.14) & (np.abs(lat) < world.ego.robot_radius + 0.12)
                room = min(3.8, float(longit[blocked].min()) - world.ego.robot_radius - 0.16) if blocked.any() else 3.8
            else:
                room = 3.8
            if room < 0.65:
                continue
            fwd, left = float(room * ray[0]), float(room * ray[1])
            candidates[mark_id] = (fwd, left)
            labels[mark_id] = f"M{mark_id}: {room:.1f}m @ {ang_deg:+d}deg_left"
            if annotated is not None:
                cam_fwd = max(0.35, min(room, 3.2) - 0.25)
                cam_left = (cam_fwd / max(0.35, fwd)) * left
                u = int(w * 0.5 - focal * cam_left / cam_fwd)
                v = int(h * 0.5 + focal * 0.66 / cam_fwd)
                if 16 <= u < w - 16 and 16 <= v < h - 16:
                    image_xy[mark_id] = (u / w, v / h)
                    color = (40, 210, 80) if room >= 2.2 else (0, 165, 255)
                    cv2.circle(annotated, (u, v), 15, color, -1, cv2.LINE_AA)
                    cv2.circle(annotated, (u, v), 15, (255, 255, 255), 2, cv2.LINE_AA)
                    cv2.putText(
                        annotated, str(mark_id), (u - 6, v + 6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.58, (10, 10, 10), 2, cv2.LINE_AA,
                    )
            mark_id += 1

        jpg_bytes = None
        if annotated is not None:
            # Downscale to 480w (16:9 -> 480x270) for ~2x faster vision prefill while preserving markers & signals
            if w > 480:
                nh = int(round(h * (480.0 / w)))
                annotated = cv2.resize(annotated, (480, nh), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if ok:
                jpg_bytes = buf.tobytes()
        return jpg_bytes, candidates, labels, image_xy

    def _build_prompt(
        self,
        world: WorldState,
        obs: RawSensorBundle,
        labels: dict[int, str],
        has_pub_map: bool,
    ) -> str:
        ego = world.ego
        road = world.road
        tl = world.traffic
        fwd, left = route_target(world, lookahead=3.5, max_macro_horizon=12.0)
        tgt_dist = math.hypot(fwd, left)
        tgt_bearing_deg = math.degrees(math.atan2(left, fwd))
        track_tag = getattr(obs, "eval_track", "track-c")
        hint = getattr(obs, "guidance_hint", "") or ""

        # Dynamic agents table (pure sensor, top 5 nearest)
        ag_lines = []
        for a in world.agents[:5]:
            rel_t = "oncoming" if a.is_oncoming else ("crossing" if a.is_crossing else "same-dir")
            ag_lines.append(
                f"{a.agent_type}(fwd={a.rel_forward:.1f}m,left={a.rel_left:+.1f}m,"
                f"surf={a.surface_dist_m:.1f}m,v={a.speed:.1f}m/s,ttc={min(9.9,a.ttc_s):.1f}s,{rel_t})"
            )
        ag_text = "; ".join(ag_lines) if ag_lines else "none within sensor range"

        # Visual detections summary (especially valuable for llm-agent)
        vd_lines = []
        for vd in world.visual_detections[:5]:
            extra = f":{vd.light_color}" if vd.category == "TRAFFIC_LIGHT" else ""
            vd_lines.append(f"{vd.category}{extra}(fwd={vd.rel_forward:.1f}m,left={vd.rel_left:+.1f}m)")
        vd_text = "; ".join(vd_lines) if vd_lines else "none"

        hist_text = " | ".join(self._history) if self._history else "none"
        map_desc = (
            "Image 2 is a public top-down OSM-style street map (static buildings/roads/walkways, "
            "broad blue corridor, red goal pin, blue GPS arrow — zero dynamic actors or signals)."
            if has_pub_map
            else ""
        )

        common_state = (
            f"=== URBAN SIDEWALK NAVIGATION ({track_tag.upper()}, t={obs.sim_time:.1f}s) ===\n"
            f"Mission: next legal target dist={tgt_dist:.1f}m, bearing={tgt_bearing_deg:+.0f}deg (+LEFT/-RIGHT), "
            f"total_remaining={world.goal.remaining_route_m:.1f}m. "
            f"{('Guidance: ' + hint) if hint else ''}\n"
            f"Ego: speed={ego.speed:.2f}m/s, stuck={ego.stuck_duration_s:.1f}s, "
            f"oscillation={ego.oscillation_score:.2f}, net_move_4s={ego.net_progress_4s_m:.1f}m.\n"
            f"LiDAR Near Clear: front={road.front_clear_m:.1f}m, left={road.left_clear_m:.1f}m, right={road.right_clear_m:.1f}m | "
            f"Wall Facades: L={road.left_wall_dist_m:.1f}m, R={road.right_wall_dist_m:.1f}m | "
            f"VehLaneSide={road.veh_lane_side:+.0f} (+1=L,-1=R).\n"
            f"LiDAR Long-Horizon (6-14m): L={road.long_clear_left_m:.1f}m, C={road.long_clear_center_m:.1f}m, R={road.long_clear_right_m:.1f}m | "
            f"BestGap={math.degrees(road.best_gap_left_rad):+.0f}deg_left (depth={road.best_gap_depth_m:.1f}m, deadend_risk={road.ahead_deadend_risk:.2f}).\n"
            f"Perceived Traffic: state={tl.state}(conf={tl.confidence:.2f},stop_dist={tl.dist_to_stop_line_m:.1f}m), "
            f"crosswalk={tl.crosswalk_detected}, work_zone={tl.work_zone_ahead}, visual_dets=[{vd_text}].\n"
            f"Nearby Dynamic Agents: {ag_text}.\n"
            f"Recent Decisions: {hist_text}\n"
            f"Working Memory: {self._memory_note}\n"
        )

        if self.mode == "vlm-skill-agent":
            return (
                common_state
                + f"Image 1 is first-person RGB with numbered navigable ground markers. {map_desc}\n"
                + f"Available markers: {json.dumps(labels)}\n"
                + "Choose mode (CRUISE if clear ahead, STOP only if actively blocked by red light/stop sign/pedestrian <2m, REVERSE if dead-end stuck) and output ONLY one JSON object."
            )

        vision_note = (
            f"Image 1 is first-person RGB with numbered green/orange navigable ground markers M1..M{len(labels)}. {map_desc}\n"
            if self.mode == "vlm-agent"
            else "No camera image is attached; rely strictly on the structured LiDAR, visual-detection, and geometry summary above.\n"
        )
        return (
            common_state
            + vision_note
            + f"Navigable Ground Markers: {json.dumps(labels)}\n"
            + "Choose GO toward the best clear marker aligned with target bearing if the path ahead is clear; WAIT only if actively blocked by a red light, stop sign, or close agent (<2m). Output ONLY one JSON object."
        )

    def _should_query(self, world: WorldState, obs: RawSensorBundle) -> bool:
        if self.mode in ("vlm-agent", "vlm-skill-agent") and obs.rgb is None:
            return False
        if obs.sim_time + 1e-6 >= self._next_query_t:
            return True
        # Early interrupt if a sudden close traffic signal or near obstacle emerges
        if (obs.sim_time - self._last_query_t) >= 0.35:
            if world.traffic.state in ("RED", "STOP_SIGN", "GUARD_CLOSED") and world.traffic.dist_to_stop_line_m < 3.5:
                if self._speed_mps > 0.15 and not self._active_params.full_stop_hold:
                    return True
            if world.road.front_clear_m < 1.15 and self._speed_mps > 0.35:
                return True
        return False

    def _query_vllm(self, world: WorldState, obs: RawSensorBundle) -> None:
        if self.mode in ("vlm-agent", "vlm-skill-agent") and obs.rgb is None:
            raise RuntimeError(f"{self.mode} requires rendered RGB observation")

        jpg_bytes, candidates, labels, image_xy = self._build_som_overlay(world, obs)
        track_tag = getattr(obs, "eval_track", "track-c")
        has_pub_map = (
            self.mode != "llm-agent"
            and track_tag == "track-b"
            and getattr(obs, "public_map_rgb", None) is not None
        )
        prompt = self._build_prompt(world, obs, labels, has_pub_map)

        if self.mode == "vlm-skill-agent":
            sys_msg = {
                "role": "system",
                "content": (
                    "You are an autonomous sidewalk robot planner. Primary goal: MAKE FORWARD PROGRESS safely to reach the destination. "
                    "When front_clear >= 1.5m, Perceived Traffic is NONE/GREEN, and no pedestrian/vehicle blocks within 2.0m, you MUST set mode=\"CRUISE\" and v_max=0.85..1.15. "
                    "Set mode=\"STOP\" ONLY if a RED light / STOP_SIGN / GUARD_CLOSED / close blocking agent (<2.0m) is active RIGHT NOW. Never stop on an empty clear sidewalk! "
                    "Stay on sidewalks, never jaywalk into vehicle lanes, use lateral_bias (+left/-right) to pass obstacles smoothly. "
                    "Output ONLY one compact valid JSON object on a single line (no markdown, no prose). "
                    'Schema: {"mode":"CRUISE"|"STOP"|"REVERSE","v_max":<0.0..1.25>,"lateral_bias":<-2.0..2.0,+L/-R>,"reason":"<max 6 words>","memory":"<max 8 words>"} '
                    'Example when clear: {"mode":"CRUISE","v_max":0.95,"lateral_bias":0.0,"reason":"clear sidewalk ahead","memory":"cruising toward goal"}'
                ),
            }
        else:
            sys_msg = {
                "role": "system",
                "content": (
                    "You are an autonomous sidewalk robot controller. Primary goal: MAKE FORWARD PROGRESS safely to reach the destination. "
                    "When front_clear >= 1.5m, Perceived Traffic is NONE/GREEN, and no pedestrian/vehicle blocks within 2.0m, you MUST choose decision=\"GO\" with the clear marker closest to target bearing and speed_mps=0.8..1.1. "
                    "Choose \"WAIT\" ONLY if a RED light / STOP_SIGN / GUARD_CLOSED / close blocking agent (<2.0m) is active RIGHT NOW. Never wait on an empty clear sidewalk! "
                    "Stay on sidewalks, never jaywalk into vehicle lanes, avoid collisions and oscillation. "
                    "Output ONLY one compact valid JSON object on a single line (no markdown, no prose). "
                    'Schema: {"decision":"GO"|"WAIT"|"TURN_LEFT"|"TURN_RIGHT"|"REVERSE","mark_id":<int or 0>,"speed_mps":<0.0..1.2>,"reason":"<max 6 words>","memory":"<max 8 words>"} '
                    'Example when clear: {"decision":"GO","mark_id":4,"speed_mps":0.9,"reason":"clear path toward target","memory":"advancing straight"}'
                ),
            }
        if self.mode == "llm-agent":
            messages = [sys_msg, {"role": "user", "content": prompt}]
        else:
            content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            if jpg_bytes is not None:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg_bytes).decode()},
                })
            if has_pub_map:
                ok_m, map_buf = cv2.imencode(
                    ".jpg",
                    cv2.cvtColor(obs.public_map_rgb, cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 82],
                )
                if ok_m:
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(map_buf.tobytes()).decode()},
                    })
            messages = [sys_msg, {"role": "user", "content": content}]

        import os as _os
        m_low = self.model.lower()
        always_think = any(k in m_low for k in ("deepseek-r1", "qwq", "thinking"))
        enable_think = always_think or (_os.environ.get("VLM_ENABLE_THINKING", "0") == "1")
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": 768 if enable_think else self.max_tokens,
            "messages": messages,
        }
        if not always_think:
            payload["chat_template_kwargs"] = {"enable_thinking": enable_think}
        t0 = time.perf_counter()
        raw_reply = ""
        decoded: dict[str, Any] | None = None
        try:
            resp = self.http.post(self.url + "/chat/completions", json=payload, timeout=self.timeout_s)
            resp.raise_for_status()
            body = resp.json()
            msg = body["choices"][0]["message"]
            raw_reply = str(msg.get("content") or msg.get("reasoning_content") or "")
            usage = body.get("usage") or {}
            self.total_prompt_tokens += int(usage.get("prompt_tokens", 0))
            self.total_completion_tokens += int(usage.get("completion_tokens", 0))
            decoded = extract_json_object(raw_reply)
        except Exception as exc:
            self.error_count += 1
            raw_reply = f"ERROR: {exc}"
        lat_ms = (time.perf_counter() - t0) * 1000.0
        self.vlm_calls += 1
        self.latencies_ms.append(lat_ms)

        moved_since = math.hypot(world.ego.x - self._last_query_pos[0], world.ego.z - self._last_query_pos[1])
        self._last_query_t = obs.sim_time
        self._last_query_pos = (world.ego.x, world.ego.z)
        self._next_query_t = obs.sim_time + self.interval

        fwd_goal, left_goal = route_target(world, lookahead=3.5, max_macro_horizon=12.0)
        parsed_ok = isinstance(decoded, dict)
        if parsed_ok:
            self.parse_ok_count += 1
            mem = str(decoded.get("memory") or "").strip()
            if mem:
                self._memory_note = mem[:160]

        if self.mode == "vlm-skill-agent":
            p = FieldParams()
            if parsed_ok:
                mode_str = str(decoded.get("mode", "")).upper().strip()
                try:
                    raw_v = float(decoded.get("v_max", 0.90))
                except (TypeError, ValueError):
                    raw_v = 0.90
                try:
                    raw_lat = float(decoded.get("lateral_bias", 0.0))
                except (TypeError, ValueError):
                    raw_lat = 0.0
                p.lateral_bias = float(np.clip(raw_lat, -2.2, 2.2))
                p.corridor_slack_m = max(0.45, abs(p.lateral_bias) + 0.50)
                if mode_str == "STOP":
                    p.v_max = 0.0
                    p.full_stop_hold = True
                    p.yield_wait = True
                    p.reverse_escape = False
                elif mode_str == "REVERSE":
                    p.v_max = float(np.clip(raw_v if raw_v > 0.1 else 0.45, 0.2, 0.6))
                    p.full_stop_hold = False
                    p.yield_wait = False
                    p.reverse_escape = True
                elif mode_str == "CRUISE" or mode_str == "GO":
                    p.v_max = float(np.clip(raw_v if raw_v > 0.05 else 0.85, 0.25, 1.30))
                    p.full_stop_hold = False
                    p.yield_wait = False
                    p.reverse_escape = False
                else:
                    # Backward compatibility if a model emits legacy boolean fields
                    p.v_max = float(np.clip(raw_v, 0.0, 1.30))
                    p.full_stop_hold = bool(decoded.get("full_stop_hold", False))
                    p.yield_wait = bool(decoded.get("yield_wait", False))
                    p.reverse_escape = bool(decoded.get("reverse_escape", False))
                p.reason = str(decoded.get("reason") or "")[:120]
                p.mode_tag = "VLM_SKILL_AGENT"
            else:
                p.v_max = 0.0
                p.yield_wait = True
                p.reason = "vLLM JSON parse fallback pause"
            self._active_params = p.clamp_safe(world.ego.robot_max_speed)
            self._history.append(
                f"t={obs.sim_time:.1f}s(d={moved_since:.1f}m):v={p.v_max:.2f},lat={p.lateral_bias:+.1f},stop={int(p.full_stop_hold)}"
            )
            self.decisions.append({
                "time_s": round(obs.sim_time, 2),
                "valid": parsed_ok,
                "latency_ms": round(lat_ms, 1),
                "params": {"v_max": p.v_max, "lateral_bias": p.lateral_bias, "full_stop_hold": p.full_stop_hold, "yield_wait": p.yield_wait},
                "reason": p.reason,
            })
            self.last_prediction = {
                "goal_m": (fwd_goal, left_goal),
                "decision": f"[{self.model}] v={p.v_max:.2f} lat={p.lateral_bias:+.2f} ({p.reason})",
                "latency_ms": round(lat_ms, 1),
            }
            return

        # Direct Action / Waypoint Agent (`vlm-agent` or `llm-agent`)
        decision = "WAIT"
        mark_id = 0
        speed_mps = 0.75
        reason = ""
        if parsed_ok:
            decision = str(decoded.get("decision", "WAIT")).upper().strip()
            try:
                mark_id = int(decoded.get("mark_id", 0) or 0)
            except (TypeError, ValueError):
                mark_id = 0
            try:
                speed_mps = float(np.clip(float(decoded.get("speed_mps", 0.75)), 0.0, 1.25))
            except (TypeError, ValueError):
                speed_mps = 0.75
            reason = str(decoded.get("reason") or "")[:140]

        self._target_world = None
        self._rotation_rad_s = 0.0
        self._speed_mps = speed_mps
        if decision == "GO" and mark_id in candidates:
            mf, ml = candidates[mark_id]
            ego = world.ego
            s_y, c_y = math.sin(ego.yaw), math.cos(ego.yaw)
            self._target_world = (ego.x + s_y * mf - c_y * ml, ego.z - c_y * mf - s_y * ml)
        elif decision == "GO" and candidates:
            # Nearest valid marker to goal bearing
            goal_ang = math.atan2(left_goal, fwd_goal)
            best_m = min(candidates, key=lambda k: abs(math.atan2(candidates[k][1], candidates[k][0]) - goal_ang))
            mf, ml = candidates[best_m]
            ego = world.ego
            s_y, c_y = math.sin(ego.yaw), math.cos(ego.yaw)
            self._target_world = (ego.x + s_y * mf - c_y * ml, ego.z - c_y * mf - s_y * ml)
            mark_id = best_m
        elif decision == "TURN_LEFT":
            self._rotation_rad_s = 0.85
            self._speed_mps = 0.0
        elif decision == "TURN_RIGHT":
            self._rotation_rad_s = -0.85
            self._speed_mps = 0.0
        elif decision == "REVERSE":
            self._reverse_until = obs.sim_time + 0.65
            self._speed_mps = 0.0
        else:
            self._speed_mps = 0.0

        self._history.append(f"t={obs.sim_time:.1f}s(d={moved_since:.1f}m):{decision}(M{mark_id},v={self._speed_mps:.1f})")
        self.decisions.append({
            "time_s": round(obs.sim_time, 2),
            "valid": parsed_ok,
            "latency_ms": round(lat_ms, 1),
            "decision": decision,
            "mark_id": mark_id,
            "speed_mps": round(self._speed_mps, 2),
            "reason": reason,
        })
        self.last_prediction = {
            "goal_m": (fwd_goal, left_goal),
            "waypoint_m": candidates.get(mark_id),
            "menu": [
                {"id": k, "name": labels[k], "image_xy": image_xy.get(k), "point_m": candidates[k]}
                for k in candidates
            ],
            "selected": mark_id,
            "decision": f"[{self.model}] {decision} M{mark_id}: {reason}",
            "latency_ms": round(lat_ms, 1),
        }

    def act(self, world: WorldState, obs: RawSensorBundle) -> ActionCommand:
        self.last_prediction = None
        if self._should_query(world, obs):
            self._query_vllm(world, obs)

        if self.mode == "vlm-skill-agent" and self.lattice is not None:
            action, _ = self.lattice.compute_action(world, self._active_params)
            return action

        if obs.sim_time < self._reverse_until:
            return ActionCommand(throttle=-0.26, turn=0.0, brake=False)
        if self._target_world is None:
            return command(world, 0.0, self._rotation_rad_s)
        rel_pt = relative(world.ego, self._target_world[0] - world.ego.x, self._target_world[1] - world.ego.z)
        return track_waypoint(world, rel_pt, limit=max(0.25, self._speed_mps))
