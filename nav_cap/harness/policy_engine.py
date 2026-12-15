"""Top-level Code-Only-as-Policy Agent combining Perception, Skill Library, Vector Field & Safety Shield."""
from __future__ import annotations

from collections import deque
import math
from pathlib import Path
import time
from typing import Any

import numpy as np
import yaml

from nav_cap.field.streamline_controller import StreamlineController
from nav_cap.harness.api_primitives import SkillApiContext
from nav_cap.harness.safety_shield import SafetyShield
from nav_cap.harness.sandbox import AstSandbox
from nav_cap.perception.pipeline import PerceptionPipeline
from nav_cap.skills.registry import SkillRegistry
from nav_cap.types import ActionCommand, FieldParams, RawSensorBundle, WorldState


def load_config(config_path: Path | str | None = None) -> dict[str, Any]:
    path = Path(config_path) if config_path else Path(__file__).resolve().parents[2] / "configs" / "nav_cap_default.yaml"
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


class CodeOnlyPolicyAgent:
    """End-to-end physical-sensor CoaP navigation agent.

    Default mode (`code-only`): 0 LLM/VLM calls at inference (>100 Hz pure Python).
    Hybrid mode (`code+rare-vlm`): identical fast loop + event-gated rare VLM semantic oracle (<2% frames).
    """

    def __init__(
        self,
        cfg: dict[str, Any] | None = None,
        *,
        mode: str = "code-only",
        registry_path: Path | str | None = None,
        vlm_base_url: str | None = None,
        vlm_model: str | None = None,
    ) -> None:
        self.cfg = load_config() if cfg is None else dict(cfg)
        self.mode = mode
        vlm_cfg = dict(self.cfg.get("rare_vlm", {}))
        vlm_cfg["enabled"] = (mode == "code+rare-vlm")
        if vlm_base_url:
            vlm_cfg["base_url"] = vlm_base_url
        if vlm_model:
            vlm_cfg["model"] = vlm_model
        self.cfg["rare_vlm"] = vlm_cfg

        self.sandbox = AstSandbox(max_exec_ms=10.0)
        self.registry = SkillRegistry(registry_path=registry_path, sandbox=self.sandbox)
        self.perception = PerceptionPipeline(self.cfg)
        self.controller = StreamlineController(self.cfg.get("field", {}))
        self.shield = SafetyShield(self.cfg.get("shield", {}))

        self._user_overrides: dict[str, float] = {}
        self._last_action: ActionCommand | None = None
        self._obstacle_brakes: deque[tuple[float, float]] = deque(maxlen=128)
        self._last_waiting = False
        self._fallback_count = 0
        self._step_count = 0
        self._last_world: WorldState | None = None
        self._last_params: FieldParams | None = None
        self._last_streamline: list[tuple[float, float]] = []
        self._last_fired_skills: list[str] = []
        self._last_step_ms: float = 0.0

    def reset(self, *, seed: int | None = None) -> None:
        self.perception.reset()
        self.controller.reset(seed=seed)
        self.shield.reset()
        self._last_action = None
        self._obstacle_brakes.clear()
        self._last_waiting = False
        self._fallback_count = 0
        self._step_count = 0
        self._last_world = None
        self._last_params = None
        self._last_streamline = []
        self._last_fired_skills = []

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.perception.vlm_oracle.enabled = (mode == "code+rare-vlm")

    def set_field_overrides(self, overrides: dict[str, float]) -> None:
        """Allow live UI sliders to modulate field parameters without editing skill code."""
        self._user_overrides = {k: float(v) for k, v in overrides.items()}

    def _base_params(self) -> FieldParams:
        f = self.cfg.get("field", {})
        return FieldParams(
            v_max=float(f.get("v_max", 1.35)),
            k_tangent=float(f.get("k_tangent", 1.45)),
            k_lane=float(f.get("k_lane", 1.10)),
            k_boundary=float(f.get("k_boundary", 1.85)),
            k_repulse=float(f.get("k_repulse", 1.35)),
            w_vortex=float(f.get("w_vortex", 1.35)),
            social_radius=float(f.get("social_radius", 1.25)),
            lateral_bias=float(f.get("lateral_bias", -0.15)),
        )

    def _fallback_params(self, world: WorldState) -> FieldParams:
        self._fallback_count += 1
        return FieldParams(
            v_max=0.65,
            k_tangent=1.2,
            k_lane=1.6,
            k_boundary=2.4,
            k_repulse=1.6,
            w_vortex=1.6,
            social_radius=1.55,
            lateral_bias=0.0,
            stop_line_active=(world.traffic.state in ("RED", "YELLOW", "GUARD_CLOSED")),
            stop_line_dist_m=world.traffic.dist_to_stop_line_m,
            active_skill="FallbackSafeSkill",
            mode_tag="FALLBACK_SAFE_CRUISE",
            reason="Sandbox fallback conservative policy",
        ).clamp_safe(world.ego.robot_max_speed)

    def act(self, obs: RawSensorBundle, *, blocking_vlm: bool = False) -> ActionCommand:
        t0 = time.perf_counter()
        self._step_count += 1

        # Layer 1: Pure physical perception skills
        world = self.perception.process(
            obs,
            last_action=self._last_action,
            intentionally_waiting=self._last_waiting,
            blocking_vlm=blocking_vlm,
        )

        # Compare requested and executed commands. Intermittent tracking gaps
        # should neither erase a prolonged veto nor turn a traffic wait into one.
        while self._obstacle_brakes and self._obstacle_brakes[0][0] <= world.sim_time - 2.0:
            self._obstacle_brakes.popleft()
        if abs(world.ego.speed) >= 0.12 or self._last_waiting:
            self._obstacle_brakes.clear()
        world.ego.obstacle_brake_s = sum(dt for _, dt in self._obstacle_brakes)

        # Layer 2: Deterministic Layered Code-Only Skill Router (under AST Sandbox)
        previous_pass_m = None
        last = self._last_world
        if (last is not None and self._last_params is not None
                and self._last_params.mode_tag == "PREDICTIVE_PASS"
                and 0.0 < world.sim_time - last.sim_time <= .5
                and last.road.tangent_x * world.road.tangent_x + last.road.tangent_z * world.road.tangent_z > .95):
            previous_pass_m = self._last_params.lateral_bias
        ctx = SkillApiContext(world, self._base_params(), previous_pass_m=previous_pass_m)
        fired: list[str] = []
        active_skill = "ManifoldCruiseSkill"
        had_error = False
        for rec, fn in self.registry.ordered_skills():
            activated, _, err = self.sandbox.run_skill(fn, ctx)
            if err:
                had_error = True
                continue
            if activated:
                fired.append(rec.name)
                active_skill = rec.name

        if not fired and had_error:
            params = self._fallback_params(world)
        else:
            params = ctx.result()
            params.active_skill = active_skill

        # Apply optional live UI parameter overrides (clamped safely)
        if self._user_overrides:
            if "v_max_scale" in self._user_overrides:
                params.v_max *= self._user_overrides["v_max_scale"]
            for key in ("k_tangent", "k_boundary", "w_vortex", "social_radius", "k_repulse"):
                if key in self._user_overrides:
                    setattr(params, key, self._user_overrides[key])
            params.clamp_safe(world.ego.robot_max_speed)

        # Layer 3: Continuous BEV Vector Field + RK4 Streamline + Kinematic Tracking
        raw_action, streamline = self.controller.compute_action(world, params)

        # Layer 4: Independent Safety Shield
        safe_action = self.shield.filter(raw_action, world)

        if (raw_action.throttle > 0 and safe_action.brake
                and safe_action.shield_reason.startswith(("HARD_TTC_STOP", "HARD_LIDAR_STOP"))
                and not (params.full_stop_hold or params.stop_line_active or params.yield_wait)):
            self._obstacle_brakes.append((world.sim_time, world.step_dt))
        self._last_action = safe_action
        # ONLY pause stuck timer on active traffic-rule holds (RED/GUARD/STOP_SIGN);
        # NEVER decay stuck_s during social yield_wait or obstacle braking (breaks school-08-s03 deadlocks!)
        self._last_waiting = bool(
            params.full_stop_hold and world.traffic.state in ("RED", "GUARD_CLOSED", "STOP_SIGN")
        )
        self._last_world = world
        self._last_params = params
        self._last_streamline = streamline
        self._last_fired_skills = fired
        self._last_step_ms = (time.perf_counter() - t0) * 1000.0
        return safe_action

    def telemetry(self, *, include_arrows: bool = False) -> dict[str, Any]:
        """Rich telemetry snapshot for Web Testing Studio & Failure Forensics."""
        w = self._last_world
        p = self._last_params
        a = self._last_action
        if w is None or p is None or a is None:
            return {}
        active_rec = self.registry.get(p.active_skill)
        out: dict[str, Any] = {
            "sim_time": round(w.sim_time, 3),
            "step_ms": round(self._last_step_ms, 2),
            "mode": self.mode,
            "registry_version": self.registry.version,
            "ego": {
                "x": round(w.ego.x, 3),
                "z": round(w.ego.z, 3),
                "yaw": round(w.ego.yaw, 3),
                "speed": round(w.ego.speed, 3),
                "yaw_rate": round(w.ego.yaw_rate, 3),
                "stuck_s": round(w.ego.stuck_duration_s, 2),
                "traction_est": round(w.ego.traction_est, 2),
                "lidar_dropout": round(w.ego.lidar_dropout_ratio, 2),
                "radius": w.ego.robot_radius,
            },
            "road": {
                "s": round(w.road.s, 2),
                "total_length": round(w.road.total_length, 2),
                "center_offset_m": round(w.road.center_offset_m, 2),
                "kappa_ego": round(w.road.curvature_ego, 3),
                "max_curvature": round(w.road.max_curvature, 3),
                "left_clear_m": round(w.road.left_clear_m, 2),
                "right_clear_m": round(w.road.right_clear_m, 2),
                "front_clear_m": round(w.road.front_clear_m, 2),
                "corridor_width_m": round(w.road.corridor_width_m, 2),
                "occlusion_edge": bool(w.road.occlusion_edge_ahead),
                "next_turn_dist_m": round(w.road.next_turn_dist_m, 1),
                "next_turn_angle_deg": round(math.degrees(w.road.next_turn_angle_rad), 1),
                "active_seg_rem_m": round(w.road.active_seg_rem_m, 1),
            },
            "traffic": {
                "state": w.traffic.state,
                "dist_m": round(w.traffic.dist_to_stop_line_m, 2),
                "confidence": round(w.traffic.confidence, 2),
                "crosswalk": w.traffic.crosswalk_detected,
                "work_zone": w.traffic.work_zone_ahead,
                "cross_gap_s": round(w.traffic.cross_traffic_gap_s, 2),
                "source": w.traffic.source,
            },
            "goal": {
                "x": round(w.goal.goal_x, 2),
                "z": round(w.goal.goal_z, 2),
                "dist_m": round(w.goal.dist_m, 2),
                "remaining_m": round(w.goal.remaining_route_m, 2),
                "checkpoints_remaining": w.goal.checkpoints_remaining,
            },
            "policy": {
                "active_skill": p.active_skill,
                "fired_skills": list(self._last_fired_skills),
                "mode_tag": p.mode_tag,
                "reason": p.reason,
                "source_code": active_rec.source_code if active_rec else "",
                "field_params": {
                    "v_max": round(p.v_max, 2),
                    "k_tangent": round(p.k_tangent, 2),
                    "k_lane": round(p.k_lane, 2),
                    "k_boundary": round(p.k_boundary, 2),
                    "k_repulse": round(p.k_repulse, 2),
                    "w_vortex": round(p.w_vortex, 2),
                    "social_radius": round(p.social_radius, 2),
                    "lateral_bias": round(p.lateral_bias, 2),
                    "stop_line_active": p.stop_line_active,
                    "full_stop_hold": p.full_stop_hold,
                    "yield_wait": p.yield_wait,
                },
            },
            "action": {
                "throttle": round(a.throttle, 3),
                "turn": round(a.turn, 3),
                "brake": a.brake,
                "shield_triggered": a.shield_triggered,
                "shield_reason": a.shield_reason,
            },
            "agents": [
                {
                    "id": ag.track_id,
                    "x": round(ag.x, 2),
                    "z": round(ag.z, 2),
                    "vx": round(ag.vx, 2),
                    "vz": round(ag.vz, 2),
                    "r": round(ag.radius, 2),
                    "type": ag.agent_type,
                    "dist_m": round(ag.dist_m, 2),
                    "ttc_s": round(min(ag.ttc_s, 9.9), 2),
                    "visual_confirmed": bool(ag.visual_confirmed),
                }
                for ag in w.agents[:20]
            ],
            "visual_detections": [
                {
                    "label": vd.label,
                    "cat": vd.category,
                    "score": round(vd.score, 2),
                    "bbox": [round(float(v), 4) for v in vd.bbox_norm],
                    "dist_m": round(vd.dist_m, 1) if vd.dist_m < 28.0 else None,
                    "light": vd.light_color if vd.category == "TRAFFIC_LIGHT" else "",
                }
                for vd in w.visual_detections[:16]
            ],
            "vision": self.perception.vision_skill.stats(),
            "groups": [
                {
                    "id": g.group_id,
                    "ax": round(g.ax, 2),
                    "az": round(g.az, 2),
                    "bx": round(g.bx, 2),
                    "bz": round(g.bz, 2),
                    "r": round(g.radius, 2),
                    "count": g.member_count,
                }
                for g in w.groups[:8]
            ],
            "streamline": [[round(x, 2), round(z, 2)] for x, z in self._last_streamline],
            "candidate_arcs": self.controller.last_candidate_arcs,
            "vlm": self.perception.vlm_oracle.stats(),
            "fallback_rate_pct": round(100.0 * self._fallback_count / max(1, self._step_count), 3),
        }

        # Downsampled local LiDAR hits in world XZ for crisp BEV rendering
        if w.raw_lidar_valid and w.raw_lidar_ranges is not None:
            ranges = w.raw_lidar_ranges
            step = max(1, len(ranges) // 120)
            idx = np.arange(0, len(ranges), step)
            r = ranges[idx]
            a_arr = w.raw_lidar_angle_min + idx * w.raw_lidar_angle_step
            ok = np.isfinite(r) & (r > 0.15) & (r < min(14.0, w.raw_lidar_max_range * 0.95))
            if np.any(ok):
                fx, fz = math.sin(w.ego.yaw), -math.cos(w.ego.yaw)
                rx, rz = math.cos(w.ego.yaw), math.sin(w.ego.yaw)
                ro = r[ok]
                ao = a_arr[ok]
                px = w.ego.x + (fx * np.cos(ao) + rx * np.sin(ao)) * ro
                pz = w.ego.z + (fz * np.cos(ao) + rz * np.sin(ao)) * ro
                out["lidar_pts"] = [[round(float(x), 2), round(float(z), 2)] for x, z in zip(px, pz)]
            else:
                out["lidar_pts"] = []

        # Local manifold polyline slice near ego
        if w.manifold_samples is not None:
            s_col = w.manifold_samples[:, 6]
            near = (s_col >= w.road.s - 8.0) & (s_col <= w.road.s + 24.0)
            pts_m = w.manifold_samples[near]
            stride = max(1, len(pts_m) // 60)
            out["manifold_pts"] = [
                [round(float(row[0]), 2), round(float(row[1]), 2), round(float(row[7]), 3)]
                for row in pts_m[::stride]
            ]

        if include_arrows:
            out["field_arrows"] = self.controller.sample_bev_arrows(w, p, half_extent_m=6.5, grid_count=9)

        return out
