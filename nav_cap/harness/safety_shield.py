"""Independent deterministic SafetyShield (Layer 4 last-resort physical guard).

Operates directly on raw 2D LiDAR + WorldState before issuing [throttle, turn, brake].
Never relies on LLM or skill outputs for hard collision / red-light / speed-cap protection.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from nav_cap.types import ActionCommand, WorldState


class SafetyShield:
    """Hard physical safety filter enforcing collision-cone brake, speed cap & signal stop."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.hard_stop_margin_m = float(cfg.get("hard_stop_margin_m", 0.42))
        self.ttc_brake_s = float(cfg.get("ttc_brake_s", 0.65))
        self.crossing_speed_cap = float(cfg.get("crossing_speed_cap_mps", 1.02))
        self.open_speed_cap = float(cfg.get("open_speed_cap_mps", 1.75))

    def filter(self, action: ActionCommand, world: WorldState) -> ActionCommand:
        ego = world.ego
        throttle = float(np.clip(action.throttle, -1.0, 1.0))
        turn = float(np.clip(action.turn, -1.0, 1.0))
        brake = bool(action.brake)
        triggered = False
        reason = ""

        # 1. Raw 2D LiDAR forward collision envelope: smooth proportional deceleration before hard stop
        if throttle > 0.0 and not brake and world.raw_lidar_valid and world.raw_lidar_ranges is not None:
            ranges = world.raw_lidar_ranges
            n = len(ranges)
            angles = world.raw_lidar_angle_min + np.arange(n, dtype=np.float32) * world.raw_lidar_angle_step
            front_mask = np.abs(angles) <= math.radians(78.0)
            if np.any(front_mask):
                r_front = ranges[front_mask]
                a_front = angles[front_mask]
                lat_signed = r_front * np.sin(a_front)
                lat = np.abs(lat_signed)
                fwd = r_front * np.cos(a_front)
                fwd_ego = fwd + 0.35
                # True forward bumper tube (go2 half-width=0.21m -> 0.37m corridor) strictly ahead of nose!
                # Side flank walls parallel to the robot (lat > 0.28 and fwd_ego < 0.42) do NOT block if
                # steering away from that wall!
                body_hw = max(0.28, ego.robot_radius * 0.80)
                direct_front = (lat <= body_hw) & (fwd_ego > 0.32)
                corner_into = (
                    (lat <= ego.robot_radius + 0.08)
                    & (fwd_ego > 0.20)
                    & (((lat_signed < 0.0) & (turn <= 0.04)) | ((lat_signed >= 0.0) & (turn >= -0.04)))
                )
                in_corridor = np.isfinite(r_front) & (r_front > 0.005) & (direct_front | corner_into)
                if np.any(in_corridor):
                    min_fwd = float(np.min(fwd[in_corridor]))
                    d_ego = np.hypot(fwd_ego[in_corridor], lat[in_corridor])
                    min_dego = float(np.min(d_ego))
                    base_stop = 0.38 if ego.speed < 0.38 else self.hard_stop_margin_m
                    stop_dist = base_stop + max(0.0, ego.speed) * 0.32
                    slow_dist = stop_dist + 0.90
                    if min_fwd < stop_dist or (min_dego < ego.robot_radius + 0.16 and min_fwd < 0.30):
                        throttle = 0.0
                        brake = True
                        triggered = True
                        reason = f"HARD_LIDAR_STOP(f={min_fwd:.2f}m,d={min_dego:.2f}m)"
                        if world.road.left_clear_m > world.road.right_clear_m + 0.15:
                            turn = float(np.clip(turn - 0.35, -1.0, 1.0))
                        elif world.road.right_clear_m > world.road.left_clear_m + 0.15:
                            turn = float(np.clip(turn + 0.35, -1.0, 1.0))
                    elif min_fwd < slow_dist:
                        # Smooth proportional speed taper -> avoids bang-bang jerk!
                        frac = max(0.15, (min_fwd - stop_dist) / max(0.1, slow_dist - stop_dist))
                        throttle = min(throttle, throttle * frac)

        # 1b. Independent 3D Metric Depth forward guard (dpts is in robot-center frame -> add ego.robot_radius!)
        if throttle > 0.0 and not brake and world.depth_pts_fr is not None and len(world.depth_pts_fr) > 0:
            dpts = world.depth_pts_fr
            in_d = (dpts[:, 0] > 0.12) & (np.abs(dpts[:, 1]) <= ego.robot_radius + 0.20)
            if np.any(in_d):
                min_d_fwd = float(np.min(dpts[in_d, 0]))
                stop_d = ego.robot_radius + 0.32 + max(0.0, ego.speed) * 0.34
                slow_d = stop_d + 0.95
                if min_d_fwd < stop_d:
                    throttle = 0.0
                    brake = True
                    triggered = True
                    reason = f"HARD_DEPTH_STOP({min_d_fwd:.2f}m<{stop_d:.2f}m)"
                elif min_d_fwd < slow_d:
                    frac = max(0.12, (min_d_fwd - stop_d) / max(0.1, slow_d - stop_d))
                    throttle = min(throttle, throttle * frac)

        # 2. Imminent dynamic agent TTC emergency brake
        if throttle > 0.0 and not brake:
            for ag in world.agents:
                if ag.rel_forward > 0.02 and abs(ag.rel_left) < ego.robot_radius + ag.radius + 0.36:
                    if ag.surface_dist_m < 0.48 or (ag.ttc_s < max(self.ttc_brake_s, 1.15) and ag.dist_m < 2.8):
                        throttle = 0.0
                        brake = True
                        triggered = True
                        reason = f"HARD_TTC_STOP(id={ag.track_id},ttc={ag.ttc_s:.2f}s,d={ag.surface_dist_m:.2f}m)"
                        break

        # 3. Hard traffic signal / guard / stop-sign hold at stop edge
        tl = world.traffic
        if throttle > 0.0 and not brake:
            if tl.state in ("RED", "GUARD_CLOSED") and tl.confidence >= 0.55 and 0.0 <= tl.dist_to_stop_line_m < 2.4:
                throttle = 0.0
                brake = True
                triggered = True
                reason = f"HARD_SIGNAL_STOP({tl.state},d={tl.dist_to_stop_line_m:.1f}m)"
            elif tl.state == "STOP_SIGN" and not tl.stop_sign_cleared and 0.0 <= tl.dist_to_stop_line_m < 1.75:
                throttle = 0.0
                brake = True
                triggered = True
                reason = "HARD_STOP_SIGN_HOLD"
            elif tl.state == "YIELD_TRAFFIC" and tl.cross_traffic_gap_s < 1.6 and tl.dist_to_stop_line_m < 2.6:
                throttle = 0.0
                brake = True
                triggered = True
                reason = f"HARD_CROSS_TRAFFIC_YIELD(gap={tl.cross_traffic_gap_s:.1f}s)"

        # 4. Speed-limit governor (prevents speeding penalties in crosswalks & open sidewalks)
        if throttle > 0.0 and not brake:
            speed_cap = self.crossing_speed_cap if tl.crosswalk_detected else self.open_speed_cap
            # Also cap speed when close to pedestrians to avoid `personal-space` & `no-yield` (>0.88m/s)
            near_ped = any(
                a.agent_type in ("PED", "BIKE") and a.rel_forward > 0.1 and a.dist_m < 2.8 and abs(a.rel_left) < 1.35
                for a in world.agents
            )
            if near_ped:
                speed_cap = min(speed_cap, 0.80)
            max_thr = float(np.clip(speed_cap / max(0.5, ego.robot_max_speed), 0.0, 1.0))
            if throttle > max_thr:
                throttle = max_thr
                if not reason:
                    reason = f"SPEED_CAP({speed_cap:.2f}m/s)"

        return ActionCommand(
            throttle=throttle,
            turn=turn,
            brake=brake,
            shield_triggered=triggered,
            shield_reason=reason,
        )
