"""Independent deterministic SafetyShield (Layer 4 last-resort physical guard).

Operates directly on raw 2D LiDAR + WorldState before issuing [throttle, turn, brake].
Never relies on LLM or skill outputs for hard collision / red-light / speed-cap protection.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from nav_cap.types import ActionCommand, TrackedAgent, WorldState


class SafetyShield:
    """Hard physical safety filter enforcing collision-cone brake, speed cap & signal stop."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.hard_stop_margin_m = float(cfg.get("hard_stop_margin_m", 0.48))
        self.ttc_brake_s = float(cfg.get("ttc_brake_s", 0.95))
        self.crossing_speed_cap = float(cfg.get("crossing_speed_cap_mps", 1.00))
        self.open_speed_cap = float(cfg.get("open_speed_cap_mps", 1.75))
        self._prev_sector_min: np.ndarray | None = None
        self._prev_sim_time: float = -1.0
        # Committed pivot-direction latch prevents 80+ left-right yaw flips during static HARD_LIDAR_STOP
        self._pivot_sign: float = 0.0  # -1.0 = LEFT turn, +1.0 = RIGHT turn
        self._pivot_until: float = -1.0
        self._pedestrian_pivot: tuple[int, float, float, float, float] | None = None
        self._near_hold_until = -1.0
        self._last_close_scan = -1.0
        self._flank_risk: tuple[int, float] | None = None
        self._near_person_until = -1.
        self._resume_after = -1.

    def reset(self) -> None:
        self._prev_sector_min = None
        self._prev_sim_time = -1.0
        self._pivot_sign = 0.0
        self._pivot_until = -1.0
        self._pedestrian_pivot = None
        self._near_hold_until = -1.0
        self._last_close_scan = -1.0
        self._flank_risk = None
        self._near_person_until = -1.
        self._resume_after = -1.

    def _stationary_pedestrian_turn(self, world: WorldState, blocker: TrackedAgent) -> float | None:
        ego, road, traffic = world.ego, world.road, world.traffic
        crossing_hold = traffic.state in ("RED", "YELLOW", "YIELD_TRAFFIC", "GUARD_CLOSED") or (
            traffic.state == "STOP_SIGN" and not traffic.stop_sign_cleared
        )
        if (crossing_hold or not world.raw_lidar_valid or ego.stuck_duration_s < 4.0 or abs(ego.speed) > 0.10
                or blocker.agent_type != "PED" or not blocker.visual_confirmed or blocker.speed > 0.16
                or blocker.surface_dist_m < 0.16 or abs(blocker.rel_left) < 0.55 or blocker.ttc_s < 2.5):
            return None
        go_right = blocker.rel_left > 0.0
        side_clear = road.front_right_clear_m if go_right else road.front_left_clear_m
        side_depth = road.long_clear_right_m if go_right else road.long_clear_left_m
        traffic_lane = road.veh_lane_side < -0.5 if go_right else road.veh_lane_side > 0.5
        side_obstructed = any(
            a.track_id != blocker.track_id and a.dist_m < 1.8
            and ((a.rel_left < 0.0) if go_right else (a.rel_left > 0.0))
            for a in world.agents
        )
        if side_clear < 1.2 or side_depth < 2.5 or traffic_lane or side_obstructed:
            return None
        if self._pedestrian_pivot is not None:
            tid, start_x, start_z, goal_yaw, deadline = self._pedestrian_pivot
            if tid == blocker.track_id and math.hypot(ego.x - start_x, ego.z - start_z) < 0.55:
                if world.sim_time >= deadline:
                    return None
                error = math.atan2(math.sin(goal_yaw - ego.yaw), math.cos(goal_yaw - ego.yaw))
                return float(np.clip(0.85 * error, -0.38, 0.38))
        goal_yaw = ego.yaw + (0.38 if go_right else -0.38)
        self._pedestrian_pivot = (blocker.track_id, ego.x, ego.z, goal_yaw, world.sim_time + 1.4)
        return 0.32 if go_right else -0.32

    def filter(self, action: ActionCommand, world: WorldState) -> ActionCommand:
        ego = world.ego
        throttle = float(np.clip(action.throttle, -1.0, 1.0))
        turn = float(np.clip(action.turn, -1.0, 1.0))
        brake = bool(action.brake)
        triggered = False
        reason = ""

        # A pedestrian can leave the camera at the shoulder while still
        # converging. Arm on a close pass, even under an existing brake.
        if self._flank_risk is not None:
            track, last = self._flank_risk
            if (world.sim_time - last <= .25
                    and not any(a.track_id == track for a in world.agents)):
                self._near_hold_until = max(self._near_hold_until, last + 2.25)
            self._flank_risk = None
        for a in world.agents:
            if (a.agent_type == "PED" and -.30 < a.rel_forward < .35
                    and .60 < abs(a.rel_left) < 1.15 and a.surface_dist_m < .30
                    and (.02 < a.ttc_s < .9 or (ego.speed > .30 and a.rel_forward > 0.))):
                self._flank_risk = (a.track_id, world.sim_time)
                break

        # 0. Raw 2D LiDAR Angular-Sector Closing-Rate TTC (zero-lag near-field mover guard!)
        # Always update sector history even when braking so TTC is fresh the instant motion resumes.
        sector_closing_brake = False
        sector_closing_reason = ""
        if world.raw_lidar_valid and world.raw_lidar_ranges is not None and len(world.raw_lidar_ranges) > 0:
            ranges = world.raw_lidar_ranges
            n = len(ranges)
            angles = world.raw_lidar_angle_min + np.arange(n, dtype=np.float32) * world.raw_lidar_angle_step
            # 10 sectors spanning [-60 deg, +60 deg] (12 deg each)
            n_sec = 10
            sec_min = np.full(n_sec, 10.0, dtype=np.float32)
            in_fov = np.isfinite(ranges) & (ranges > 0.08) & (ranges < 6.0) & (np.abs(angles) <= math.radians(60.0))
            if np.any(in_fov):
                af = angles[in_fov]
                rf = ranges[in_fov]
                s_idx = np.clip(((af + math.radians(60.0)) / math.radians(12.0)).astype(np.int32), 0, n_sec - 1)
                for si, rv in zip(s_idx, rf):
                    if rv < sec_min[si]:
                        sec_min[si] = rv
            dt_s = world.sim_time - self._prev_sim_time if self._prev_sim_time >= 0.0 else 0.0
            if self._prev_sector_min is not None and 0.02 <= dt_s <= 0.35 and abs(ego.yaw_rate) < 0.38:
                # Only treat a central sector (indices 1..8 = [-48 deg, +48 deg]) as an approaching dynamic mover
                # when it was already tracked inside 4.2m on the previous scan (rejects background->object step jumps!)
                closing = (self._prev_sector_min - sec_min) / dt_s
                for si in range(1, n_sec - 1):
                    r_prev = float(self._prev_sector_min[si])
                    r_now = float(sec_min[si])
                    c_now = float(closing[si])
                    if r_prev < 4.2 and r_now < 1.75 and max(0.75, abs(ego.speed) + 0.50) < c_now < 7.5:
                        sec_ttc = max(0.0, (r_now - 0.32) / max(c_now, 0.1))
                        if sec_ttc < 1.15 or r_now < 0.78:
                            sector_closing_brake = True
                            sector_closing_reason = f"RAW_LIDAR_CLOSING_TTC(r={r_now:.2f}m,v={c_now:.1f},ttc={sec_ttc:.2f}s)"
                            break
            self._prev_sector_min = sec_min
            self._prev_sim_time = world.sim_time

        if throttle > 0.0 and not brake and sector_closing_brake:
            throttle = 0.0
            brake = True
            triggered = True
            reason = sector_closing_reason

        # 0b. Rear-bumper safety guard when reversing (properly subtracts front LiDAR +0.35m offset!)
        if throttle < 0.0 and not brake:
            rear_blocked = False
            rear_reason = ""
            if world.raw_lidar_valid and world.raw_lidar_ranges is not None and len(world.raw_lidar_ranges) > 0:
                ranges = world.raw_lidar_ranges
                n = len(ranges)
                angles = world.raw_lidar_angle_min + np.arange(n, dtype=np.float32) * world.raw_lidar_angle_step
                ok = (np.abs(angles) >= math.radians(102.0)) & np.isfinite(ranges) & (ranges > 0.12)
                if np.any(ok):
                    rr = ranges[ok]
                    aa = angles[ok]
                    back_center = -(rr * np.cos(aa)) - 0.35
                    in_rear = (np.abs(rr * np.sin(aa)) <= ego.robot_radius + 0.18) & (back_center > 0.05)
                    if np.any(in_rear):
                        r_bumper = float(np.min(back_center[in_rear])) - ego.robot_radius
                        if r_bumper < 0.48:
                            rear_blocked = True
                            rear_reason = f"HARD_REAR_LIDAR_STOP(clear={r_bumper:.2f}m)"
            if not rear_blocked:
                for ag in world.agents:
                    if ag.rel_forward < 0.15 and abs(ag.rel_left) < ego.robot_radius + ag.radius + 0.65 and ag.surface_dist_m < 0.95:
                        rear_blocked = True
                        rear_reason = f"HARD_REAR_AGENT_STOP(id={ag.track_id},d={ag.surface_dist_m:.2f}m)"
                        break
            if rear_blocked:
                throttle = 0.0
                brake = True
                triggered = True
                reason = rear_reason

        # 1. Raw 2D LiDAR forward collision envelope: true geometric bumper cone (zero false side-wall freezes!)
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
                # True forward bumper tube:
                #   - Full chassis width + 0.08m (0.54m for go2) ONLY strictly ahead of the bumper
                #     (fwd_ego > r_ego + 0.12 = 0.58m -> fwd > 0.23m) so parallel side walls beside our
                #     shoulders (market-09-s15, native-02-x04) NEVER falsely freeze forward motion, while
                #     pedestrians/obstacles ahead of the nose (native-04-s08) are still stopped early!
                #   - Narrow nose core (lat <= r_ego * 0.70 = 0.32m) directly on the nose (fwd_ego > 0.32m).
                #   - Corner guard ONLY when actively steering INTO the side obstacle (|turn| > 0.08).
                #   - Filter r_front > 0.10m to reject canopy/self-hit 0.02m LiDAR artifacts (native-01-s03).
                direct_front = (
                    ((lat <= ego.robot_radius + 0.08) & (fwd_ego > ego.robot_radius + 0.12))
                    | ((lat <= max(0.28, ego.robot_radius * 0.70)) & (fwd_ego > 0.32))
                )
                corner_into = (
                    (lat <= ego.robot_radius + 0.12)
                    & (fwd_ego > 0.36)
                    & (((lat_signed < 0.0) & (turn < -0.08)) | ((lat_signed >= 0.0) & (turn > 0.08)))
                )
                in_corridor = np.isfinite(r_front) & (r_front > 0.10) & (direct_front | corner_into)
                if np.any(in_corridor):
                    min_fwd = float(np.min(fwd[in_corridor]))
                    d_ego = np.hypot(fwd_ego[in_corridor], lat[in_corridor])
                    min_dego = float(np.min(d_ego))
                    # When starting slowly past an outer-edge obstacle (lat > r_ego), allow closer 0.24m creep
                    # so parallel poles/planters at lat=0.50m don't freeze standstill starts!
                    inner_mask = in_corridor & (lat <= ego.robot_radius)
                    has_inner = bool(np.any(inner_mask))
                    base_stop = (0.38 if has_inner else 0.24) if ego.speed < 0.28 else self.hard_stop_margin_m
                    stop_dist = base_stop + max(0.0, ego.speed) * 0.42
                    slow_dist = stop_dist + 1.15
                    if min_fwd < stop_dist or (min_dego < ego.robot_radius + 0.16 and min_fwd < 0.32):
                        throttle = 0.0
                        triggered = True
                        reason = f"HARD_LIDAR_STOP(f={min_fwd:.2f}m,d={min_dego:.2f}m)"
                        if min_dego < ego.robot_radius + .26 and min_fwd < .30:
                            # A persistent wall already blocks translation.
                            # Do not repeatedly cancel a stationary pivot.
                            if world.sim_time - self._last_close_scan > .45:
                                self._near_hold_until = max(self._near_hold_until, world.sim_time + 1.15)
                            self._last_close_scan = world.sim_time
                        # When already nearly stopped before a STATIC obstacle (no close human), release wheel lock
                        # (`brake=False`) and pivot smoothly with a 1.35s committed direction latch (ZERO left-right chatter!)
                        human_close = any(a.agent_type in ("PED", "BIKE") and a.dist_m < 1.35 for a in world.agents)
                        if abs(ego.speed) < 0.14 and not human_close:
                            brake = False
                            road = world.road
                            # Check if existing committed latch is still valid & physically open
                            latch_valid = (world.sim_time < self._pivot_until) and (abs(self._pivot_sign) > 0.5)
                            if latch_valid:
                                side_c = road.front_left_clear_m if self._pivot_sign < 0 else road.front_right_clear_m
                                opp_c = road.front_right_clear_m if self._pivot_sign < 0 else road.front_left_clear_m
                                if side_c < 0.55 and opp_c > 1.35:
                                    latch_valid = False
                            if not latch_valid:
                                # Pick pivot side using long-horizon 6-14m gap foresight & roadway avoidance!
                                l_sc = (
                                    0.85 * road.long_clear_left_m
                                    + 0.70 * road.front_left_clear_m
                                    + 0.35 * road.left_clear_m
                                    + (1.4 if road.best_gap_left_rad > 0.14 and road.best_gap_depth_m > 2.4 else 0.0)
                                    - (3.0 if road.veh_lane_side > 0.5 else 0.0)
                                )
                                r_sc = (
                                    0.85 * road.long_clear_right_m
                                    + 0.70 * road.front_right_clear_m
                                    + 0.35 * road.right_clear_m
                                    + (1.4 if road.best_gap_left_rad < -0.14 and road.best_gap_depth_m > 2.4 else 0.0)
                                    - (3.0 if road.veh_lane_side < -0.5 else 0.0)
                                )
                                self._pivot_sign = -1.0 if l_sc >= r_sc else 1.0
                                self._pivot_until = world.sim_time + 1.35
                            turn = 0.68 * self._pivot_sign
                        else:
                            brake = True
                            if abs(self._pivot_sign) > 0.5 and world.sim_time < self._pivot_until:
                                turn = float(np.clip(turn + 0.35 * self._pivot_sign, -1.0, 1.0))
                            elif world.road.left_clear_m > world.road.right_clear_m + 0.15:
                                turn = float(np.clip(turn - 0.35, -1.0, 1.0))
                            elif world.road.right_clear_m > world.road.left_clear_m + 0.15:
                                turn = float(np.clip(turn + 0.35, -1.0, 1.0))
                    elif min_fwd < slow_dist:
                        frac = max(0.14, (min_fwd - stop_dist) / max(0.1, slow_dist - stop_dist))
                        throttle = min(throttle, throttle * frac)

        # 1b. Independent 3D Metric Depth forward guard (dpts is in robot-center frame -> add ego.robot_radius!)
        if throttle > 0.0 and not brake and world.depth_pts_fr is not None and len(world.depth_pts_fr) > 0:
            dpts = world.depth_pts_fr
            in_d = (dpts[:, 0] > 0.22) & (np.abs(dpts[:, 1]) <= ego.robot_radius + 0.16)
            if np.any(in_d):
                min_d_fwd = float(np.min(dpts[in_d, 0]))
                stop_d = ego.robot_radius + 0.36 + max(0.0, ego.speed) * 0.42
                slow_d = stop_d + 1.05
                if min_d_fwd < stop_d:
                    throttle = 0.0
                    brake = True
                    triggered = True
                    reason = f"HARD_DEPTH_STOP({min_d_fwd:.2f}m<{stop_d:.2f}m)"
                elif min_d_fwd < slow_d:
                    frac = max(0.12, (min_d_fwd - stop_d) / max(0.1, slow_d - stop_d))
                    throttle = min(throttle, throttle * frac)

        # 2. Imminent dynamic agent TTC emergency brake (stricter cyclist & vehicle protection + safe bypass!)
        if throttle > 0.0 and not brake:
            for ag in world.agents:
                if ag.agent_type == "VEH":
                    lat_pad, surf_cut, ttc_cut, dist_cut = 0.65, 1.05, 2.30, 7.5
                elif ag.agent_type == "BIKE":
                    lat_pad, surf_cut, ttc_cut, dist_cut = 0.58, 0.88, 2.15, 6.2
                else:
                    lat_pad, surf_cut, ttc_cut, dist_cut = 0.44, 0.66, max(self.ttc_brake_s, 1.50), 3.6
                # Only allow slow crawl bypass past a strictly STATIONARY FLANKING pedestrian (>0.72m surface, >0.76m lateral);
                # NEVER bypass for moving pedestrians, bikes, vehicles, or anyone near the bumper!
                if (
                    ego.stuck_duration_s > 2.6
                    and ag.agent_type == "PED"
                    and ag.speed < 0.12
                    and ag.surface_dist_m > 0.72
                    and abs(ag.rel_left) > 0.76
                ):
                    continue
                if ag.rel_forward > -0.02 and abs(ag.rel_left) < ego.robot_radius + ag.radius + lat_pad:
                    # For an oncoming fast BIKE at 1.4..5.5m while we are actively sidestepping away (|turn| > 0.18),
                    # DO NOT freeze dead still in the cyclist's lane — let the robot finish sidestepping out of its path!
                    if ag.agent_type == "BIKE" and ag.surface_dist_m > 1.25 and abs(turn) > 0.18:
                        evading_away = (ag.rel_left >= 0.0 and turn > 0.18) or (ag.rel_left < 0.0 and turn < -0.18)
                        if evading_away:
                            continue
                    if ag.surface_dist_m < surf_cut or (ag.ttc_s < ttc_cut and ag.dist_m < dist_cut):
                        throttle = 0.0
                        brake = True
                        triggered = True
                        reason = f"HARD_TTC_STOP(id={ag.track_id},t={ag.agent_type},ttc={ag.ttc_s:.2f}s,d={ag.surface_dist_m:.2f}m)"
                        if (ag.agent_type in ("PED", "BIKE") and ag.speed > .35
                                and ag.surface_dist_m < 1.05 and abs(ag.rel_left) < .80):
                            self._near_hold_until = max(self._near_hold_until, world.sim_time + 1.15)
                        pivot_turn = self._stationary_pedestrian_turn(world, ag)
                        if pivot_turn is not None:
                            turn = pivot_turn
                            reason += "_PIVOT_AWAY"
                        break

        # 2b. Independent Visual PED/BIKE Near-Field Guard (protects even before Kalman tracker locks!)
        if throttle > 0.0 and not brake and world.visual_detections:
            for vd in world.visual_detections:
                if vd.category in ("PED", "BIKE") and vd.score >= 0.30 and 0.15 < vd.rel_forward < 1.65 and abs(vd.rel_left) < 0.90:
                    if ego.stuck_duration_s > 2.6 and abs(vd.rel_left) > 0.52 and vd.rel_forward > 0.80:
                        continue
                    if vd.rel_forward < 1.15 and abs(vd.rel_left) < 0.68:
                        throttle = 0.0
                        brake = True
                        triggered = True
                        reason = f"HARD_VISUAL_{vd.category}_STOP(f={vd.rel_forward:.2f}m,l={vd.rel_left:.2f}m)"
                        break
                    throttle = min(throttle, 0.18)

        # 2c. Visual Water / Drop-Off Edge Guard (prevents walking into canals when 2D LiDAR sees 9m clear!)
        if throttle > 0.0 and not brake and world.diagnostics.get("water_hazard_ahead"):
            throttle = 0.0
            brake = True
            triggered = True
            reason = "HARD_WATER_EDGE_STOP"
            # Steer strongly back toward the reference route centerline
            turn = float(np.clip(-1.0 if world.road.center_offset_m < 0.0 else 1.0, -1.0, 1.0))

        # 3. Hard traffic signal / guard / stop-sign hold at stop edge
        tl = world.traffic
        if throttle > 0.0 and not brake:
            if tl.state in ("RED", "GUARD_CLOSED") and tl.confidence >= 0.48 and 0.0 <= tl.dist_to_stop_line_m < 3.2:
                throttle = 0.0
                brake = True
                triggered = True
                reason = f"HARD_SIGNAL_STOP({tl.state},d={tl.dist_to_stop_line_m:.1f}m)"
            elif tl.state == "STOP_SIGN" and not tl.stop_sign_cleared and 0.0 <= tl.dist_to_stop_line_m < 1.28:
                throttle = 0.0
                brake = True
                triggered = True
                reason = f"HARD_STOP_SIGN_HOLD(d={tl.dist_to_stop_line_m:.1f}m)"
            elif tl.state == "YIELD_TRAFFIC" and tl.cross_traffic_gap_s < 1.8 and tl.dist_to_stop_line_m < 3.2:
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

        # During a braked turn a track can coast off the shoulder while
        # the LiDAR map still shows a blocked route. Require sustained
        # clearance before restarting along it. The map measures distance
        # along the route, so leave lateral exits and braked pivots alone.
        if abs(ego.speed) < .15 and any(
            a.agent_type == "PED" and a.visual_confirmed
            and a.rel_forward > 0. and a.surface_dist_m <= .10 for a in world.agents
        ):
            self._near_person_until = world.sim_time + 1.8
        if (world.sim_time < self._near_person_until and world.raw_lidar_valid
                and world.road.front_clear_m < .5 * ego.robot_radius):
            self._resume_after = world.sim_time + .6
        if (world.sim_time < self._resume_after and throttle > 0. and not brake
                and abs(world.road.heading_err_rad) < math.pi / 3):
            throttle, brake, triggered = 0., True, True
            reason = "PEDESTRIAN_RESTART_HOLD"

        # A person crossing the sensor blind spot may disappear for several
        # observations. Keep the brake on through the gap. Only new evidence
        # of a close obstacle above can extend the hold.
        if world.sim_time < self._near_hold_until:
            if not triggered:
                reason = "NEAR_CONTACT_HOLD"
            throttle, turn, brake, triggered = 0.0, 0.0, True, True

        if not triggered and ego.speed > 0.35 and world.sim_time > self._pivot_until:
            self._pivot_sign = 0.0

        return ActionCommand(
            throttle=throttle,
            turn=turn,
            brake=brake,
            shield_triggered=triggered,
            shield_reason=reason,
        )
