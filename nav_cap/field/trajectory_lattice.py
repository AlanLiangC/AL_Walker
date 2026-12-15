"""Active-Segment Route-Guided Smooth Trajectory Lattice Planner (LiDAR + Metric Depth).

Key principles:
  1. Strong Navigation Backbone: clamps lookahead strictly to the active route
     segment vertex (`active_seg_end`) until arrival, eliminating corner-cutting
     on narrow NavMesh sidewalks while producing razor-straight smooth travel on
     long corridors.
  2. Honest Front-Hemisphere Physical Perception: fuses raw 2D LiDAR + 3D Metric
     Depth mid-body band (catching pedestrians & low curbs missed by 1-line LiDAR).
  3. Silky-Smooth Control: continuous throttle speed tapering + rate-limited
     acceleration & steering (avoiding bang-bang brake spikes -> very low jerk).
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from nav_cap.types import ActionCommand, FieldParams, WorldState


_BASE_CURVATURES = np.array(
    [
        -1.50, -1.10, -0.80, -0.56, -0.38, -0.24, -0.14, -0.06,
        0.0,
        0.06, 0.14, 0.24, 0.38, 0.56, 0.80, 1.10, 1.50,
    ],
    dtype=np.float64,
)


@dataclass(frozen=True, slots=True)
class _YieldTurn:
    x: float
    z: float
    yaw: float
    side: float
    track_id: int
    until: float
    retried: bool = False


class SmoothTrajectoryLatticePlanner:
    """Route-first receding-horizon smooth arc lattice with LiDAR+Depth fusion."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.horizon_m = float(cfg.get("horizon_m", 2.4))
        self.n_samples = int(cfg.get("lattice_samples", 14))
        self.stalled_route_realign = bool(cfg.get("stalled_route_realign", False))
        self.route_realign_actor_clearance_m = max(2.6, float(cfg.get("route_realign_actor_clearance_m", 2.6)))
        self._fixed_seed = cfg.get("stochastic_seed", None)
        self.reset()

    def reset(self, *, seed: int | None = None) -> None:
        self._rng = np.random.default_rng(self._fixed_seed if seed is None else seed)
        self._prev_kappa = 0.0
        self._prev_v_cmd = 0.0
        self._prev_turn_cmd = 0.0
        self._smooth_shift_r = 0.0
        self._lat_integral = 0.0
        self._escape_phase = "NONE"  # "NONE" | "BACKUP" | "BYPASS"
        self._escape_timer = 0.0
        self._escape_side = 0.0  # +1.0 = LEFT, -1.0 = RIGHT
        self._escape_start_pos = (0.0, 0.0)
        self._escape_start_s = 0.0
        self._escape_attempts = 0
        self._last_escape_end_t = -99.0
        self._last_escape_s = -99.0
        self._last_agent_near_t = -99.0
        self._last_bike_t = -99.0
        self._bike_rejoin_until = -1.0
        self._passing_side = 0.
        self._passing_until = -1.
        # Temporally committed legal-set stochastic state (human-like variability without jitter!)
        self._commit_kappa_target: float | None = None
        self._commit_until: float = -1.0
        self._commit_lat_drift_r: float = 0.0
        self._drift_retarget_t: float = -1.0
        self._drift_goal_r: float = 0.0
        self._pivot_latch_sign: float = 0.0
        self._pivot_latch_until: float = -1.0
        self._route_realign_sign = 0.0
        self._route_rejoin_until = -1.0
        self._social_pivot: tuple[float, float, float, float] | None = None
        self._yield_pivot: _YieldTurn | None = None
        self._gap_pivot: tuple[float, float, float, float] | None = None
        self._last_best_arc: list[tuple[float, float]] = []
        self._last_candidate_arcs: list[tuple[bool, bool, list[tuple[float, float]]]] = []

    @staticmethod
    def _rear_clear_m(world: WorldState) -> float:
        """True clearance behind rear bumper using rolling static SDF (covers 120-deg rear LiDAR blind spot!) + agents."""
        min_c = 2.5
        ego = world.ego
        r_ego = ego.robot_radius
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        # 1. Query rolling static EDT-SDF strictly behind the robot (remembers walls/trees/poles we just passed!)
        if world.sdf_grid is not None and world.sdf_grid.size > 0:
            h, w = world.sdf_grid.shape
            res = max(0.05, float(world.sdf_res_m))
            for d_back in (0.45, 0.75, 1.05, 1.35):
                wx = ego.x - fx * d_back
                wz = ego.z - fz * d_back
                gx = int(math.floor((wx - world.sdf_origin_x) / res))
                gz = int(math.floor((wz - world.sdf_origin_z) / res))
                if 0 <= gx < w and 0 <= gz < h:
                    if float(world.sdf_grid[gz, gx]) < r_ego + 0.16:
                        min_c = min(min_c, max(0.0, d_back - r_ego))
                        break
        # 2. Check side-rear LiDAR rays (102..120 deg) subtracting +0.35m front LiDAR mount offset
        if world.raw_lidar_valid and world.raw_lidar_ranges is not None and len(world.raw_lidar_ranges) > 0:
            ranges = world.raw_lidar_ranges
            n = len(ranges)
            angles = world.raw_lidar_angle_min + np.arange(n, dtype=np.float32) * world.raw_lidar_angle_step
            ok = (np.abs(angles) >= math.radians(102.0)) & np.isfinite(ranges) & (ranges > 0.12)
            if np.any(ok):
                rr = ranges[ok]
                aa = angles[ok]
                lat_rear = np.abs(rr * np.sin(aa))
                back_center = -(rr * np.cos(aa)) - 0.35
                in_rear_tube = (lat_rear <= r_ego + 0.18) & (back_center > 0.05)
                if np.any(in_rear_tube):
                    min_c = min(min_c, float(np.min(back_center[in_rear_tube])) - r_ego)
        for ag in world.agents:
            if ag.rel_forward < 0.25 and abs(ag.rel_left) < r_ego + ag.radius + 0.75:
                min_c = min(min_c, float(ag.surface_dist_m) - 0.55)
        return max(0.0, min_c)

    def _choose_escape_side(self, world: WorldState, obs_fr: np.ndarray, obs_pad: np.ndarray) -> float:
        """Choose LEFT (+1.0) or RIGHT (-1.0) using real sensor free-space & obstacle asymmetry."""
        # Measure front-left (right < -0.10) vs front-right (right > +0.10) open space within 3.6m
        left_free = 3.6
        right_free = 3.6
        left_cnt = 0
        right_cnt = 0
        if len(obs_fr) > 0:
            in_front = (obs_fr[:, 0] > -0.05) & (obs_fr[:, 0] < 3.6)
            lm = in_front & (obs_fr[:, 1] < -0.08) & (obs_fr[:, 1] > -2.4)
            rm = in_front & (obs_fr[:, 1] > 0.08) & (obs_fr[:, 1] < 2.4)
            if np.any(lm):
                ld = np.hypot(obs_fr[lm, 0], obs_fr[lm, 1]) - obs_pad[lm]
                left_free = float(np.clip(np.min(ld), 0.0, 3.6))
                left_cnt = int(np.sum(ld < 1.6))
            if np.any(rm):
                rd = np.hypot(obs_fr[rm, 0], obs_fr[rm, 1]) - obs_pad[rm]
                right_free = float(np.clip(np.min(rd), 0.0, 3.6))
                right_cnt = int(np.sum(rd < 1.6))

        # Auto-flip side ONLY if a recent escape stalled AND the opposite side actually has a deep legal corridor!
        if (
            abs(self._escape_side) > 0.5
            and (world.sim_time - self._last_escape_end_t) < 7.5
            and (world.road.s - self._last_escape_s) < 0.65
        ):
            flipped = -self._escape_side
            flip_free = left_free if flipped > 0 else right_free
            flip_long = world.road.long_clear_left_m if flipped > 0 else world.road.long_clear_right_m
            flip_is_veh = (flipped > 0 and world.road.veh_lane_side > 0.5) or (flipped < 0 and world.road.veh_lane_side < -0.5)
            if flip_free >= 1.15 and flip_long >= 2.8 and not flip_is_veh:
                return flipped

        # Score both sides: prioritize LONG-HORIZON navigable corridor depth (6-14m) + near free clearance!
        left_score = (
            1.4 * left_free
            + 0.55 * min(world.road.long_clear_left_m, 9.0)
            - 0.08 * min(left_cnt, 15)
            + 0.14 * min(world.road.left_clear_m, 3.5)
        )
        right_score = (
            1.4 * right_free
            + 0.55 * min(world.road.long_clear_right_m, 9.0)
            - 0.08 * min(right_cnt, 15)
            + 0.14 * min(world.road.right_clear_m, 3.5)
        )
        if world.road.best_gap_depth_m > 2.4 and abs(world.road.best_gap_left_rad) > 0.15:
            if world.road.best_gap_left_rad > 0.0:
                left_score += 1.25
            else:
                right_score += 1.25
        # Never escape toward an observed motor-vehicle roadway!
        if world.road.veh_lane_side > 0.5:
            left_score -= 2.4
        elif world.road.veh_lane_side < -0.5:
            right_score -= 2.4
        # On coarse/waypoint-only corridors with asymmetric facade vs roadway, prefer staying on the facade (sidewalk) side
        if world.road.mission_corridor_width_m > 2.4:
            lw, rw = world.road.left_wall_dist_m, world.road.right_wall_dist_m
            if lw < 4.5 and rw > 6.0 and lw > 1.0:
                left_score += 0.55
            elif rw < 4.5 and lw > 6.0 and rw > 1.0:
                right_score += 0.55
        # Gentle tie-breaker toward reference route centerline when already shifted far off-center on precise routes
        if world.road.mission_corridor_width_m <= 2.4:
            if world.road.center_offset_m > 0.95:
                right_score += 0.45
            elif world.road.center_offset_m < -0.95:
                left_score += 0.45
        # When both legal escape sides are nearly symmetric, add human-like stochastic symmetry breaking!
        if abs(left_score - right_score) < 0.65:
            left_score += float(self._rng.normal(0.0, 0.35))
        return 1.0 if left_score >= right_score else -1.0

    @staticmethod
    def _extract_local_obstacles(world: WorldState) -> tuple[np.ndarray, np.ndarray]:
        """Fuse raw 2D LiDAR + 3D Metric Depth + visible front movers in robot [fwd, right] frame."""
        pts_list: list[np.ndarray] = []
        pad_list: list[np.ndarray] = []

        # 1. Raw 2D LiDAR hits within 6.5m
        if world.raw_lidar_valid and world.raw_lidar_ranges is not None and len(world.raw_lidar_ranges) > 0:
            ranges = world.raw_lidar_ranges
            n = len(ranges)
            step = max(1, n // 180)
            idx = np.arange(0, n, step)
            r = ranges[idx]
            a = world.raw_lidar_angle_min + idx * world.raw_lidar_angle_step
            ok = np.isfinite(r) & (r > 0.14) & (r < min(6.5, world.raw_lidar_max_range * 0.95))
            if np.any(ok):
                ro = r[ok].astype(np.float64)
                ao = a[ok].astype(np.float64)
                fwd = ro * np.cos(ao) + 0.35
                right = ro * np.sin(ao)
                pts_list.append(np.stack([fwd, right], axis=1))
                pad_list.append(np.zeros(len(ro), dtype=np.float64))

        # 2. Fused 3D Metric Depth horizontal band (catches pedestrians, legs, bollards, low planters)
        if world.depth_pts_fr is not None and len(world.depth_pts_fr) > 0:
            dpts = world.depth_pts_fr.astype(np.float64)
            pts_list.append(dpts)
            pad_list.append(np.full(len(dpts), 0.10, dtype=np.float64))

        # 3. Short-horizon (0.0s, 0.45s, 0.95s) linear prediction for tracked movers + visually confirmed humans
        ego = world.ego
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        rx, rz = math.cos(ego.yaw), math.sin(ego.yaw)
        dyn_pts = []
        dyn_pads = []
        for ag in world.agents:
            if (ag.agent_type == "STATIC_TEMP" and not ag.visual_confirmed) or ag.dist_m > 6.5 or ag.rel_forward < -0.15:
                continue
            # Only relax padding slightly for a STATIONARY FLANKING pedestrian when stalled (>2.8s);
            # NEVER shrink padding for moving pedestrians or anyone directly in front of the bumper!
            crawl_bypass = (
                ego.stuck_duration_s >= 2.8
                and ag.agent_type == "PED"
                and ag.speed < 0.22
                and (abs(ag.rel_left) > 0.52 or ag.rel_forward < 0.35)
            )
            extra = (0.28 if crawl_bypass else 0.40) if ag.agent_type == "PED" else (0.58 if ag.agent_type == "BIKE" else 0.72)
            horizons = (0.0, 0.35) if crawl_bypass else ((0.0, 0.35, 0.75, 1.20) if ag.agent_type == "BIKE" else (0.0, 0.45, 0.95))
            for t_pred in horizons:
                px = ag.x + ag.vx * t_pred - ego.x
                pz = ag.z + ag.vz * t_pred - ego.z
                lf = px * fx + pz * fz
                lr = px * rx + pz * rz
                if -0.2 < lf < 6.5 and abs(lr) < 4.0:
                    dyn_pts.append([lf, lr])
                    dyn_pads.append(extra)

        # 3b. Emergent Social Group Hull capsules (5 dense samples + 0.52m padding prevents cutting between pairs!)
        for grp in world.groups:
            if grp.dist_m > 7.0:
                continue
            for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
                gx = grp.ax + frac * (grp.bx - grp.ax) - ego.x
                gz = grp.az + frac * (grp.bz - grp.az) - ego.z
                lf = gx * fx + gz * fz
                lr = gx * rx + gz * rz
                if -0.1 < lf < 6.5 and abs(lr) < 3.8:
                    dyn_pts.append([lf, lr])
                    dyn_pads.append(0.52)

        # 3c. Visually detected 3D work-zone cones/barriers (from Grounding-DINO + 3D Depth)
        for vd in world.visual_detections:
            if vd.category == "WORK_ZONE" and vd.score >= 0.40 and 0.2 < vd.rel_forward < 6.0 and abs(vd.rel_left) < 3.0:
                dyn_pts.append([vd.rel_forward, -vd.rel_left])
                dyn_pads.append(0.36)

        if dyn_pts:
            pts_list.append(np.asarray(dyn_pts, dtype=np.float64))
            pad_list.append(np.asarray(dyn_pads, dtype=np.float64))

        if not pts_list:
            return np.zeros((0, 2), dtype=np.float64), np.zeros(0, dtype=np.float64)
        return np.concatenate(pts_list, axis=0), np.concatenate(pad_list, axis=0)

    @staticmethod
    def _route_local_slice(world: WorldState, s_span: float = 7.0) -> np.ndarray:
        ego = world.ego
        manifold = world.manifold_samples
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        rx, rz = math.cos(ego.yaw), math.sin(ego.yaw)
        if manifold is None or len(manifold) == 0:
            dx = world.goal.goal_x - ego.x
            dz = world.goal.goal_z - ego.z
            return np.array([[dx * fx + dz * fz, dx * rx + dz * rz, 1.0]], dtype=np.float64)

        s_col = manifold[:, 6]
        s0 = world.road.s
        mask = (s_col >= s0 - 1.0) & (s_col <= s0 + s_span)
        sub = manifold[mask]
        if len(sub) == 0:
            sub = manifold[-1:]

        dx = sub[:, 0].astype(np.float64) - ego.x
        dz = sub[:, 1].astype(np.float64) - ego.z
        lf = dx * fx + dz * fz
        lr = dx * rx + dz * rz
        return np.column_stack([lf, lr, sub[:, 6].astype(np.float64)])

    @staticmethod
    def _generate_arc_local(kappa: float, length: float, n_pts: int) -> tuple[np.ndarray, np.ndarray]:
        s = np.linspace(length / n_pts, length, n_pts, dtype=np.float64)
        if abs(kappa) < 1e-4:
            return s, np.zeros_like(s)
        theta = kappa * s
        return np.sin(theta) / kappa, (1.0 - np.cos(theta)) / kappa

    def _front_corridor_clearance(self, obs_fr: np.ndarray, obs_pad: np.ndarray, half_w: float) -> float:
        """Minimum forward distance to any LiDAR/Depth/Dynamic obstacle strictly ahead of nose."""
        if len(obs_fr) == 0:
            return 9.0
        # Require obs_fr[:, 0] > 0.30 so parallel side walls beside our flank never freeze forward start!
        in_tube = (obs_fr[:, 0] > 0.30) & (np.abs(obs_fr[:, 1]) <= half_w + obs_pad)
        if not np.any(in_tube):
            return 9.0
        return float(np.min(obs_fr[in_tube, 0] - obs_pad[in_tube]))

    def _yield_turn(self, world: WorldState, params: FieldParams) -> float | None:
        """Face away from a blocked shoulder under braking, then hand back to the lattice."""
        ego, road, tl = world.ego, world.road, world.traffic
        pivot = self._yield_pivot
        if pivot and math.hypot(ego.x - pivot.x, ego.z - pivot.z) > .65:
            self._yield_pivot = pivot = None
        requested = params.mode_tag == "FLANK_YIELD_TURN" and params.yield_wait
        if not requested and (not pivot or world.sim_time >= pivot.until):
            return None
        # A turn can temporarily change the apparent speed and category of
        # a stationary person. Keep the original target through a skill change
        # only with the same, continuously observed track and an open side.
        if (params.full_stop_hold or params.stop_line_active or not world.raw_lidar_valid
                or world.diagnostics.get("water_hazard_ahead") or abs(ego.speed) > .08
                or tl.incoming_cross_traffic or tl.crosswalk_detected
                or not (tl.state in ("NONE", "GREEN")
                        or (tl.state == "STOP_SIGN" and tl.dist_to_stop_line_m > 5.))):
            return 0. if requested else None
        close = [a for a in world.agents if a.dist_m <= 2.2 and a.agent_type in ("PED", "BIKE", "VEH")]
        if len(close) != 1 or not close[0].visual_confirmed:
            return 0. if requested else None
        a = close[0]
        side = pivot.side if pivot else math.copysign(1., params.lateral_bias)
        gap = road.long_clear_left_m if side > 0 else road.long_clear_right_m
        if (a.agent_type not in ("PED", "BIKE") or a.rel_left * side >= 0
                or gap < 2.5 or road.veh_lane_side * side > 0):
            return 0. if requested else None
        # A second pedestrian can arrive during the first stationary
        # turn. Permit one fresh request after a cooldown, on the same
        # open side, without extending a pivot on a stale observation.
        retry = (pivot is not None and requested and not pivot.retried
                 and world.sim_time >= pivot.until + 4. and ego.stuck_duration_s >= 12.
                 and pivot.track_id != a.track_id and a.agent_type == "PED"
                 and a.speed < .12 and a.surface_dist_m < .30
                 and params.lateral_bias * pivot.side > 0.)
        if not pivot or retry:
            # The goal is a diverging heading, independent of the bearing
            # at which the standstill was detected.
            delta = min(1.4, max(.32, math.atan2(a.rel_forward, abs(a.rel_left)) + .48))
            self._yield_pivot = pivot = _YieldTurn(
                ego.x, ego.z, ego.yaw - side * delta, side, a.track_id, world.sim_time + 2., retry)
        if (world.sim_time >= pivot.until or pivot.track_id != a.track_id
                or (not requested and (a.agent_type != "PED" or a.speed > .32))):
            return 0. if requested else None
        error = math.atan2(math.sin(pivot.yaw - ego.yaw), math.cos(pivot.yaw - ego.yaw))
        if error * side >= -.04 or a.rel_forward < -.12:
            return 0. if requested else None
        limit = .64 if a.agent_type == "PED" else .34
        return float(np.clip(1.6 * error, -limit, limit))

    def _cyclist_clearance(self, world: WorldState, params: FieldParams) -> float:
        """Keep to the open side for a few seconds after an oncoming rider."""
        r, ego = world.road, world.ego
        if (not world.raw_lidar_valid or r.next_turn_dist_m < 4. or abs(r.heading_err_rad) > .85
                or params.stop_line_active or world.traffic.crosswalk_detected
                or world.traffic.state not in ("NONE", "GREEN") or world.traffic.incoming_cross_traffic
                or world.diagnostics.get("water_hazard_ahead")):
            self._passing_until = -1.
            return 0.
        for a in world.agents:
            if (a.agent_type != "BIKE" or not a.visual_confirmed or not .3 < a.rel_forward < 3.5
                    or a.vx * r.tangent_x + a.vz * r.tangent_z > -.6):
                continue
            lateral = (a.x - ego.x) * r.left_nx + (a.z - ego.z) * r.left_nz
            if .38 < abs(lateral) < 1.6:
                self._passing_side = -math.copysign(1., lateral)
                self._passing_until = world.sim_time + 4.
                break
        side = self._passing_side
        clearance = r.left_clear_m if side > 0 else r.right_clear_m
        if (world.sim_time >= self._passing_until or clearance < 1.6 or r.veh_lane_side * side > 0
                or r.center_offset_m * side >= .68
                or any(a.rel_left * side > 0 and a.dist_m < 2.2 for a in world.agents)):
            return 0.
        return side

    def compute_action(
        self,
        world: WorldState,
        params: FieldParams,
    ) -> tuple[ActionCommand, list[tuple[float, float]]]:
        ego = world.ego
        dt = max(0.02, world.step_dt)
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        rx, rz = math.cos(ego.yaw), math.sin(ego.yaw)

        # Track recent nearby humans so we NEVER reverse blindly into the 120-deg rear LiDAR blind spot!
        if any(a.agent_type in ("PED", "BIKE") and a.dist_m < 4.5 for a in world.agents):
            self._last_agent_near_t = world.sim_time
        if any(a.agent_type == "BIKE" and a.visual_confirmed and a.dist_m < 3.6 for a in world.agents):
            self._last_bike_t = world.sim_time

        passing_side = self._cyclist_clearance(world, params)
        turn = self._yield_turn(world, params)
        if turn is not None:
            self._prev_v_cmd = self._prev_kappa = 0.0
            self._prev_turn_cmd = turn
            self._last_best_arc = [(ego.x, ego.z)]
            self._last_candidate_arcs = []
            return ActionCommand(throttle=0., turn=turn, brake=True), self._last_best_arc

        # 1. Explicit traffic/yield hold (crisp smooth ramp down to stop cleanly before pedestrians/lines)
        if params.full_stop_hold or params.yield_wait or params.v_max < 0.04:
            self._prev_v_cmd = max(0.0, self._prev_v_cmd - 2.35 * dt)
            stop_now = self._prev_v_cmd < 0.06 and abs(ego.speed) < 0.22
            self._last_best_arc = [(ego.x, ego.z)]
            self._last_candidate_arcs = []
            self._prev_turn_cmd *= 0.6
            thr = 0.0 if stop_now else float(np.clip(self._prev_v_cmd / max(0.65, ego.robot_max_speed), 0.0, 1.0))
            return ActionCommand(throttle=thr, turn=self._prev_turn_cmd, brake=stop_now), self._last_best_arc

        # After yielding, a clear view can point across the bike stream.
        # Reacquire the straight sidewalk under braking before accelerating.
        heading = world.road.heading_err_rad
        # Even a modest yaw error toward a stream of riders consumes
        # the lateral buffer before the next rider reaches the robot.
        turning_into_stream = world.sim_time < self._passing_until and self._passing_side * heading < -.35
        if (world.sim_time - self._last_bike_t <= 3.0 and (abs(heading) > 1.25 or turning_into_stream)
                and world.road.next_turn_dist_m > 4.0 and abs(world.road.center_offset_m) < 1.2
                and abs(ego.speed) < .45 and not any(a.dist_m < 2.2 for a in world.agents)):
            self._bike_rejoin_until = world.sim_time + 1.6
            self._last_bike_t = -99.0
        if world.sim_time < self._bike_rejoin_until:
            aligned = abs(heading) <= (.16 if world.sim_time < self._passing_until else .40)
            if (aligned or not world.raw_lidar_valid or world.traffic.crosswalk_detected
                    or params.stop_line_active or world.traffic.state not in ("NONE", "GREEN")
                    or world.traffic.incoming_cross_traffic or world.diagnostics.get("water_hazard_ahead")
                    or any(a.dist_m < 2.2 for a in world.agents)):
                self._bike_rejoin_until = -1.0
            else:
                self._escape_phase = "NONE"
                self._escape_timer = self._prev_v_cmd = self._prev_kappa = 0.0
                self._prev_turn_cmd = float(np.clip(heading * .85, -.55, .55))
                self._last_best_arc = [(ego.x, ego.z)]
                self._last_candidate_arcs = []
                return ActionCommand(0., self._prev_turn_cmd, True), self._last_best_arc

        # Reorient once at this position. Never translate, reverse or keep
        # spinning if the same flank remains blocked after the turn.
        if self._social_pivot is not None:
            x, z, _, _ = self._social_pivot
            if math.hypot(ego.x - x, ego.z - z) > 0.65:
                self._social_pivot = None
        if params.mode_tag == "SOCIAL_REORIENT" and world.raw_lidar_valid:
            if self._social_pivot is None:
                target = ego.yaw - math.copysign(0.76, params.lateral_bias)
                self._social_pivot = ego.x, ego.z, target, world.sim_time + 1.4
            _, _, target, until = self._social_pivot
            error = math.atan2(math.sin(target - ego.yaw), math.cos(target - ego.yaw))
            if world.sim_time < until and abs(error) > 0.04 and error * params.lateral_bias < 0:
                self._prev_turn_cmd = float(np.clip(error, -0.36, 0.36))
                self._prev_v_cmd = 0.0
                self._last_best_arc = [(ego.x, ego.z)]
                self._last_candidate_arcs = []
                return ActionCommand(throttle=0.0, turn=self._prev_turn_cmd, brake=True), self._last_best_arc

        # A forward arc cannot negotiate a blind corner at a standstill.
        # Face the observed opening once, then recompute the arc from fresh
        # LiDAR. Re-evaluate traffic and nearby people before every turn.
        if self._gap_pivot is not None:
            x, z, _, _ = self._gap_pivot
            if math.hypot(ego.x - x, ego.z - z) > .70:
                self._gap_pivot = None
        continuing = (self._gap_pivot is not None and world.sim_time < self._gap_pivot[3]
                      and abs(ego.speed) < .06 and world.road.best_gap_depth_m > 2.8
                      and world.road.best_gap_width_m > 2 * ego.robot_radius + .55
                      and world.road.veh_lane_side * world.road.best_gap_left_rad <= 0)
        if ((params.mode_tag == "GAP_REJOIN" or continuing) and world.raw_lidar_valid
                and not world.diagnostics.get("water_hazard_ahead")
                and world.sim_time - self._last_agent_near_t > 1.2
                and not any(a.dist_m < 3.6 for a in world.agents)
                and not world.traffic.crosswalk_detected and not world.traffic.incoming_cross_traffic
                and (world.traffic.state in ("NONE", "GREEN") or
                     (world.traffic.state == "STOP_SIGN" and world.traffic.dist_to_stop_line_m > 5.0))):
            gap = world.road.best_gap_left_rad
            if self._gap_pivot is None and .30 < abs(gap) < 1.40:
                self._gap_pivot = ego.x, ego.z, ego.yaw - gap, world.sim_time + 1.55
            if self._gap_pivot is not None:
                _, _, target, deadline = self._gap_pivot
                error = math.atan2(math.sin(target - ego.yaw), math.cos(target - ego.yaw))
                if world.sim_time < deadline and abs(error) > .10 and gap * error < 0:
                    self._prev_turn_cmd = float(np.clip(error, -.44, .44))
                    self._prev_v_cmd = self._prev_kappa = 0.0
                    self._last_best_arc = [(ego.x, ego.z)]
                    self._last_candidate_arcs = []
                    return ActionCommand(throttle=0., turn=self._prev_turn_cmd, brake=True), self._last_best_arc

        # 2. Extract fused 2D LiDAR + 3D Depth + Dynamic obstacles once for both unstuck & lattice
        obs_fr_all, obs_pad_all = self._extract_local_obstacles(world)
        at_final_goal = (world.goal.checkpoints_remaining == 0 and world.goal.dist_m < 1.8)

        # 2b. Smart 2-Phase Unstuck State Machine ("BACKUP" -> "BYPASS" with rear-safety, anti-repeat & gap-commit!)
        if self._escape_phase == "BYPASS":
            self._escape_timer = max(0.0, self._escape_timer - dt)
            moved_esc = math.hypot(ego.x - self._escape_start_pos[0], ego.z - self._escape_start_pos[1])
            if (world.road.s - self._escape_start_s) >= 1.65 or (moved_esc >= 2.1 and world.road.front_clear_m > 2.2):
                self._escape_phase = "NONE"
                self._escape_timer = 0.0
                self._escape_attempts = 0
                self._last_escape_end_t = world.sim_time
                self._last_escape_s = world.road.s
            elif self._escape_timer <= 0.0:
                self._escape_phase = "NONE"
                self._last_escape_end_t = world.sim_time
                self._last_escape_s = world.road.s

        if (
            self._escape_phase == "NONE"
            and not at_final_goal
            and world.sim_time >= self._route_rejoin_until
            and (
                params.reverse_escape
                or params.mode_tag in ("ANTI_FREEZE_RECOVERY", "ANTI_OSCILLATION_BREAKOUT")
            )
            and (
                (world.sim_time - self._last_escape_end_t) >= 1.2
                or ego.stuck_duration_s >= 2.8
                or ego.oscillation_score >= 0.52
            )
        ):
            self._escape_side = self._choose_escape_side(world, obs_fr_all, obs_pad_all)
            self._escape_start_pos = (ego.x, ego.z)
            self._escape_start_s = world.road.s
            self._escape_attempts += 1
            # ONLY reverse into the 120-deg rear LiDAR blind spot when:
            #   1) ZERO pedestrians/bikes were seen within 4.5m in the last 4.5 seconds,
            #   2) Rolling SDF confirms > 0.85m clear behind rear bumper,
            #   3) Front static clutter is genuinely tight (< 0.82m), AND
            #   4) We haven't already backed up on the immediately preceding attempt (prevents fwd-back loops!).
            front_tight = self._front_corridor_clearance(obs_fr_all, obs_pad_all, max(0.32, ego.robot_radius * 0.82))
            human_recent = (world.sim_time - self._last_agent_near_t) < 4.5
            need_backup = (
                params.reverse_escape
                and (not human_recent)
                and (front_tight < 0.82)
                and (self._escape_attempts % 2 == 1)
            )
            if need_backup and self._rear_clear_m(world) > 0.85:
                self._escape_phase = "BACKUP"
                self._escape_timer = 0.60
            else:
                self._escape_phase = "BYPASS"
                self._escape_timer = max(2.80, float(params.commit_s) + 1.2)

        if self._escape_phase == "BACKUP":
            self._escape_timer = max(0.0, self._escape_timer - dt)
            backed = math.hypot(ego.x - self._escape_start_pos[0], ego.z - self._escape_start_pos[1])
            rear_c = self._rear_clear_m(world)
            front_c = self._front_corridor_clearance(obs_fr_all, obs_pad_all, max(0.30, ego.robot_radius * 0.78))
            human_recent = (world.sim_time - self._last_agent_near_t) < 4.5
            if (
                human_recent
                or rear_c < 0.60
                or self._escape_timer <= 0.0
                or backed >= 0.42
                or (backed >= 0.30 and front_c >= 0.98)
            ):
                self._escape_phase = "BYPASS"
                self._escape_timer = 2.80
                self._prev_v_cmd = 0.0
            else:
                self._prev_v_cmd = max(-0.28, self._prev_v_cmd - 1.2 * dt)
                # Closed-loop yaw target: angle nose ONLY ~26 deg toward escape_side relative to route heading
                # (NEVER blind open-loop spin that rotates 90+ deg sideways!)
                route_yaw = math.atan2(world.road.tangent_x, -world.road.tangent_z)
                target_yaw = route_yaw - 0.46 * self._escape_side
                yaw_err = math.atan2(math.sin(target_yaw - ego.yaw), math.cos(target_yaw - ego.yaw))
                turn_dir = float(np.clip(yaw_err * 0.85, -0.45, 0.45))
                self._prev_turn_cmd = 0.60 * self._prev_turn_cmd + 0.40 * turn_dir
                self._last_best_arc = [(ego.x, ego.z)]
                self._last_candidate_arcs = []
                thr_rev = float(np.clip(self._prev_v_cmd, -0.32, -0.20))
                return ActionCommand(throttle=thr_rev, turn=self._prev_turn_cmd, brake=False), self._last_best_arc

        in_bypass = (self._escape_phase == "BYPASS")

        # 3. Active-Segment-Clamped Navigation Target (ZERO corner cutting across NavMesh vertices!)
        route_loc = self._route_local_slice(world, s_span=7.0)
        seg_dx = world.road.active_seg_end_x - ego.x
        seg_dz = world.road.active_seg_end_z - ego.z
        seg_f = seg_dx * fx + seg_dz * fz
        seg_r = seg_dx * rx + seg_dz * rz
        seg_dist = math.hypot(seg_f, seg_r)

        look_dist = float(np.clip(1.05 + 0.55 * abs(ego.speed), 0.95, 2.05) * params.lookahead_scale)
        if seg_dist <= look_dist + 0.15:
            # Aim straight at the active route vertex so sharp bends are followed precisely!
            la_f, la_r = seg_f, seg_r
        else:
            # Interpolate along the straight ray toward the active segment vertex blended with route point
            target_s = world.road.s + look_dist
            idx_la = int(np.argmin(np.abs(route_loc[:, 2] - target_s)))
            # Only use manifold lookahead if it doesn't overshoot past the active vertex
            if math.hypot(route_loc[idx_la, 0], route_loc[idx_la, 1]) <= seg_dist + 0.10:
                la_f, la_r = float(route_loc[idx_la, 0]), float(route_loc[idx_la, 1])
            else:
                frac = look_dist / max(seg_dist, 1e-3)
                la_f, la_r = seg_f * frac, seg_r * frac

        # Final-goal terminal docking: disable lateral biases/cushions within 1.8m of final goal so robot glides straight in!
        if at_final_goal:
            gdx = world.goal.goal_x - ego.x
            gdz = world.goal.goal_z - ego.z
            la_f = gdx * fx + gdz * fz
            la_r = gdx * rx + gdz * rz
            seg_dist = math.hypot(la_f, la_r)

        # Wall cushion:
        #   - If a wall is tightly grazing one flank (<0.46m) while opposite side is open (>2.0m)
        #     (e.g. market-09 spawn wall at 0.33m), smoothly step up to 0.34m off the wall!
        #   - If a wall is moderately close (0.46..1.08m) with wide opposite side (>2.25m), apply gentle <=0.18m buffer.
        wall_cushion_r = 0.0
        lc, rc = world.road.left_clear_m, world.road.right_clear_m
        if not at_final_goal:
            if rc < 0.46 and lc > 2.00:
                wall_cushion_r = -min(0.34, (0.78 - rc) * 0.65)
            elif lc < 0.46 and rc > 2.00:
                wall_cushion_r = min(0.34, (0.78 - lc) * 0.65)
            elif rc < 1.08 and lc > 2.25:
                wall_cushion_r = -min(0.18, (1.08 - rc) * 0.50)
            elif lc < 1.08 and rc > 2.25:
                wall_cushion_r = min(0.18, (1.08 - lc) * 0.50)

        # Honor skill lateral_bias + corridor_slack_m + coarse BEV mission corridor width!
        is_coarse = world.road.mission_corridor_width_m > 2.4
        slack = max(0.0, float(getattr(params, "corridor_slack_m", 0.0)))
        max_skill_shift = min(2.45, 0.45 + slack) if is_coarse else min(0.75, 0.35 + slack)
        social_shift_r = 0.0
        if not at_final_goal and abs(params.lateral_bias) > 0.03:
            # lateral_bias is +LEFT, so right-frame shift is -lateral_bias
            cand_r = float(np.clip(-params.lateral_bias, -max_skill_shift, max_skill_shift))
            wall_guard = 0.85 if is_coarse else 1.00
            if cand_r < 0.0 and lc > wall_guard:
                social_shift_r = cand_r
            elif cand_r > 0.0 and rc > wall_guard:
                social_shift_r = cand_r

        max_total_shift = max(0.44, max_skill_shift)
        raw_total_shift_r = float(np.clip(wall_cushion_r + social_shift_r, -max_total_shift, max_total_shift))
        # Rate-limit lateral shift so skill transitions NEVER create step jumps or pivot-spin oscillations!
        max_dshift = (1.35 if params.mode_tag == "FAST_CYCLIST_EVADE" else 0.85) * dt
        self._smooth_shift_r += float(np.clip(raw_total_shift_r - self._smooth_shift_r, -max_dshift, max_dshift))
        total_shift_r = self._smooth_shift_r
        # Bound combined lateral target within safe sidewalk envelope (scales up on coarse/waypoint-only corridors!)
        cur_signed_d = world.road.center_offset_m  # +LEFT, -RIGHT; right-frame offset is -cur_signed_d
        lat_cap = max(0.42, min(1.85, abs(social_shift_r) + 0.30)) if is_coarse else max(0.38, min(0.85, 0.38 + slack * 0.6))
        if cur_signed_d > lat_cap and total_shift_r < 0.0:
            total_shift_r = 0.0  # already left of target envelope, don't shift further left
        elif cur_signed_d < -lat_cap and total_shift_r > 0.0:
            total_shift_r = 0.0  # already right of target envelope, don't shift further right

        if at_final_goal:
            la_r_adj = la_r
            lattice_shift_r = 0.0
        elif in_bypass:
            # If a deep 6-14m open LiDAR corridor exists while straight ahead is blocked, aim DIRECTLY
            # into that navigable corridor instead of repeatedly poking into a building block!
            gap_l = float(world.road.best_gap_left_rad)
            gap_d = float(world.road.best_gap_depth_m)
            if world.road.long_clear_center_m < 2.2 and gap_d >= 3.2:
                g_dist = min(3.2, gap_d * 0.65)
                la_f = g_dist * math.cos(gap_l)
                la_r_adj = -g_dist * math.sin(gap_l)
                lattice_shift_r = float(np.clip(-world.road.center_offset_m - 1.1 * self._escape_side, -3.2, 3.2))
            else:
                wx_la = ego.x + fx * la_f + rx * la_r
                wz_la = ego.z + fz * la_f + rz * la_r
                proj_along = (wx_la - ego.x) * world.road.tangent_x + (wz_la - ego.z) * world.road.tangent_z
                if proj_along < 1.6:
                    wx_la = ego.x + 1.8 * world.road.tangent_x
                    wz_la = ego.z + 1.8 * world.road.tangent_z
                bp_max = min(3.0, 0.65 * world.road.mission_corridor_width_m) if is_coarse else 1.48
                if self._escape_side > 0.0:
                    bypass_lat = float(np.clip(max(0.95, world.road.center_offset_m + 0.65), 0.75, bp_max))
                else:
                    bypass_lat = float(np.clip(min(-0.95, world.road.center_offset_m - 0.65), -bp_max, -0.75))
                wx_bp = wx_la + bypass_lat * world.road.left_nx
                wz_bp = wz_la + bypass_lat * world.road.left_nz
                la_f = (wx_bp - ego.x) * fx + (wz_bp - ego.z) * fz
                la_r_adj = (wx_bp - ego.x) * rx + (wz_bp - ego.z) * rz
                lattice_shift_r = -bypass_lat
        elif (world.sim_time >= self._route_rejoin_until
              and params.mode_tag in ("ANTI_FREEZE_RECOVERY", "ANTI_OSCILLATION_BREAKOUT")):
            gap_l = float(world.road.best_gap_left_rad)
            gap_d = float(world.road.best_gap_depth_m)
            if world.road.long_clear_center_m < 2.6 and gap_d >= 3.0:
                g_dist = min(3.2, gap_d * 0.65)
                la_f = g_dist * math.cos(gap_l)
                la_r_adj = -g_dist * math.sin(gap_l)
                lattice_shift_r = float(np.clip(-params.lateral_bias, -2.2, 2.2))
            else:
                la_r_adj = la_r + float(np.clip(-params.lateral_bias, -1.20, 1.20))
                lattice_shift_r = float(np.clip(-params.lateral_bias, -1.20, 1.20))
        else:
            la_r_adj = la_r + total_shift_r
            lattice_shift_r = total_shift_r

        bearing_la = math.atan2(la_r_adj, la_f)
        # Pivot ONLY when truly reversed on an open route — NEVER blind-pivot back into a blocking wall
        # while rounding a building corner/planter (independent of which higher-priority skill overwrote mode_tag!)
        bearing_raw = math.atan2(la_r, la_f)
        if self._route_realign_sign and abs(bearing_raw) < 0.38:
            self._route_realign_sign = 0.0
            self._escape_phase = "NONE"
            self._escape_timer = 0.0
            self._route_rejoin_until = world.sim_time + 3.0
            self._prev_kappa = 0.0
            self._prev_turn_cmd = 0.0
            in_bypass = False
            la_r_adj = la_r
            lattice_shift_r = 0.0
            bearing_la = bearing_raw
        stalled_backward = (
            ego.stuck_duration_s >= 6.0 and ego.net_progress_4s_m < 0.35
            and abs(bearing_raw) > 1.85 and not at_final_goal and world.sim_time >= self._route_rejoin_until
        )
        needs_realign = self.stalled_route_realign and (self._route_realign_sign != 0.0 or stalled_backward)
        if needs_realign:
            # A forward LiDAR gap cannot fix a stalled robot pointing away from
            # the route. Turn toward the active segment while still stationary.
            clearance = np.hypot(obs_fr_all[:, 0], obs_fr_all[:, 1]) - obs_pad_all
            clear_to_turn = (
                world.raw_lidar_valid and (not len(clearance) or float(np.min(clearance)) > ego.robot_radius + 0.06)
                and not any(
                    a.dist_m < self.route_realign_actor_clearance_m and a.agent_type in ("PED", "BIKE", "VEH")
                    for a in world.agents
                )
                and not params.stop_line_active and world.traffic.dist_to_stop_line_m > 2.5
            )
            if clear_to_turn:
                if not self._route_realign_sign:
                    self._route_realign_sign = math.copysign(1.0, bearing_raw)
                direction = self._route_realign_sign if abs(bearing_raw) > 2.65 else math.copysign(1.0, bearing_raw)
                target_turn = direction * min(0.64, abs(bearing_raw) * 0.85)
                self._prev_turn_cmd += float(np.clip(target_turn - self._prev_turn_cmd, -2.2 * dt, 2.2 * dt))
                self._prev_v_cmd = 0.0
                self._last_best_arc = [(ego.x, ego.z)]
                self._last_candidate_arcs = []
                return ActionCommand(throttle=0.0, turn=self._prev_turn_cmd, brake=abs(ego.speed) >= 0.12), self._last_best_arc
            self._route_realign_sign = 0.0
        detouring_wall = (
            in_bypass
            or is_coarse
            or params.horizon_scale >= 1.50
            or params.mode_tag in ("LONG_HORIZON_GAP_FORESIGHT", "ANTI_OSCILLATION_BREAKOUT", "ANTI_FREEZE_RECOVERY", "SIDEWALK_CLUTTER_SLALOM")
            or (world.road.ahead_deadend_risk > 0.22 and world.road.best_gap_depth_m > 2.8)
        )
        # Never pivot-lock out of an open forward corridor (>1.8m) on Track A/B unless truly facing backwards (>125 deg)!
        following_open_gap = detouring_wall and (world.road.long_clear_center_m >= 1.4 or world.road.best_gap_depth_m >= 2.8)
        pivot_thresh = 2.25 if following_open_gap else (1.55 if detouring_wall else (1.05 if at_final_goal else (0.72 if seg_dist < 1.2 else 1.08)))
        if (abs(bearing_raw) > pivot_thresh or (la_f < 0.05 and seg_dist > 0.45 and not at_final_goal and not detouring_wall)):
            # When detouring and bearing_raw points straight into a blocked chord, pivot toward best_gap instead!
            if detouring_wall and world.road.best_gap_depth_m >= 2.8:
                target_turn = float(np.clip(-world.road.best_gap_left_rad * 1.15, -0.78, 0.78))
            else:
                target_turn = float(np.clip(bearing_raw * 1.15, -0.78, 0.78))
            self._prev_turn_cmd += float(np.clip(target_turn - self._prev_turn_cmd, -2.2 * dt, 2.2 * dt))
            self._prev_v_cmd = max(0.0, self._prev_v_cmd - 1.35 * dt)
            stop_now = self._prev_v_cmd < 0.05 and abs(ego.speed) < 0.16
            thr = 0.0 if stop_now else float(np.clip(self._prev_v_cmd / max(0.65, ego.robot_max_speed), 0.0, 1.0))
            self._last_best_arc = [(ego.x, ego.z)]
            self._last_candidate_arcs = []
            return ActionCommand(throttle=thr, turn=self._prev_turn_cmd, brake=stop_now), self._last_best_arc

        # Natural everyday legal sidewalk drift (bounded tightly to +/-0.14m on open curbless streets where
        # 2D LiDAR cannot see curbs, and up to +/-0.36m inside genuinely bounded wide paved corridors!)
        exp_temp = float(np.clip(getattr(params, "exploration_temp", 0.08), 0.0, 1.0))
        horizon_scale = float(np.clip(getattr(params, "horizon_scale", 1.25), 0.8, 2.2))
        commit_s = float(np.clip(getattr(params, "commit_s", 1.40), 0.4, 4.0))
        taboo_weight = float(np.clip(getattr(params, "taboo_weight", 1.20), 0.0, 4.0))
        curbless_open = (lc >= 5.2 or rc >= 5.2)
        if is_coarse and not at_final_goal and abs(social_shift_r) < 0.05 and exp_temp > 0.04 and lc > 1.5 and rc > 1.5:
            if world.sim_time >= self._drift_retarget_t:
                base_lim = 0.14 if curbless_open else 0.36
                max_drift = min(base_lim, 0.28 * (lc - 1.2), 0.28 * (rc - 1.2))
                if max_drift > 0.04:
                    self._drift_goal_r = float(self._rng.uniform(-max_drift, max_drift))
                    if world.road.veh_lane_side > 0.5 and self._drift_goal_r < 0.0:
                        self._drift_goal_r = abs(self._drift_goal_r)
                    elif world.road.veh_lane_side < -0.5 and self._drift_goal_r > 0.0:
                        self._drift_goal_r = -abs(self._drift_goal_r)
                else:
                    self._drift_goal_r = 0.0
                self._drift_retarget_t = world.sim_time + max(2.2, commit_s * 1.8)
            self._commit_lat_drift_r += float(np.clip(self._drift_goal_r - self._commit_lat_drift_r, -0.18 * dt, 0.18 * dt))
        else:
            self._commit_lat_drift_r *= max(0.0, 1.0 - 1.8 * dt)

        # Pure-pursuit + Stanley + Anti-windup Integral Trim:
        # On Track A/B (`is_coarse`), use a TRUE U-shaped flat-bottom corridor (zero Stanley pull inside
        # `flat_deadband`, only gently guiding back near the corridor outer wall or final goal!)
        eval_track = getattr(world.road, "eval_track", "track-c")
        flat_deadband = (2.20 if eval_track == "track-a" else 1.65) if (is_coarse and not at_final_goal) else 0.0
        target_lat_err = world.road.center_offset_m + total_shift_r
        if is_coarse and not at_final_goal:
            # Inside flat-bottom deadband when no explicit skill shift is active, zero centerline pull!
            if abs(social_shift_r) < 0.05 and abs(world.road.center_offset_m) <= flat_deadband:
                # Aim parallel to macro corridor / legal corner direction from robot's CURRENT sidewalk offset!
                if eval_track == "track-a" and getattr(world.road, "macro_wp_count", 0) >= 2:
                    mdx = float(world.road.macro_goal_x) - ego.x
                    mdz = float(world.road.macro_goal_z) - ego.z
                    md = max(1e-3, math.hypot(mdx, mdz))
                    scale_m = min(look_dist, md) / md
                    la_f = (mdx * fx + mdz * fz) * scale_m
                    la_r_adj = (mdx * rx + mdz * rz) * scale_m + wall_cushion_r + self._commit_lat_drift_r
                else:
                    # Track B: travel parallel to corridor tangent from current lateral offset (no road-axis pull!)
                    cur_hold_r = -world.road.center_offset_m
                    la_r_adj = la_r + cur_hold_r + wall_cushion_r + self._commit_lat_drift_r
                    lattice_shift_r = cur_hold_r + wall_cushion_r + self._commit_lat_drift_r
                target_lat_err = 0.0
            else:
                # Only gently pull back if drifting beyond flat_deadband
                excess = max(0.0, abs(target_lat_err) - flat_deadband)
                target_lat_err = math.copysign(excess, target_lat_err)
            self._lat_integral *= 0.80
        elif abs(ego.speed) > 0.20 and abs(target_lat_err) < 0.9 and not in_bypass:
            self._lat_integral = float(np.clip(self._lat_integral + target_lat_err * dt, -0.45, 0.45))
        l2 = la_f * la_f + la_r_adj * la_r_adj
        stanley_gain = 0.28 if is_coarse else 1.35
        stanley_corr = 0.0 if in_bypass else math.atan2(stanley_gain * target_lat_err + 0.45 * self._lat_integral, max(0.42, abs(ego.speed) + 0.32))
        kappa_pp = float(np.clip(2.0 * la_r_adj / max(0.22, l2) + (0.28 if is_coarse else 0.78) * stanley_corr, -1.6, 1.6))

        # 4. Evaluate Multi-Horizon Smooth Curvature Lattice against LiDAR + Depth + 2-Stage SDF + Taboo Memory
        obs_fr, obs_pad = obs_fr_all, obs_pad_all
        # Ignore obstacle hits strictly behind our rear axle so trailing walls never block forward progress
        if len(obs_fr) > 0:
            ahead_mask = obs_fr[:, 0] > -0.08
            obs_fr = obs_fr[ahead_mask]
            obs_pad = obs_pad[ahead_mask]
        obs_d0 = np.hypot(obs_fr[:, 0], obs_fr[:, 1]) - obs_pad if len(obs_fr) > 0 else np.zeros(0, dtype=np.float64)

        r_ego = ego.robot_radius
        # Keep full physical clearance (r_ego + 0.16m) whenever any pedestrian/bike is nearby — NEVER shave margin near humans!
        human_near = any(a.agent_type in ("PED", "BIKE") and a.dist_m < 2.0 for a in world.agents)
        hard_clear = r_ego + (0.16 if human_near else (0.09 if in_bypass else 0.14))
        comfort_clear = r_ego + float(np.clip(params.social_radius * 0.42, 0.36, 0.68))

        # Long-horizon arc scaling (2.4m..4.3m) + 2-stage rolling-SDF lookahead (+1.6m & +3.2m beyond arc end!)
        eff_horizon_max = float(np.clip(self.horizon_m * horizon_scale, 2.2, 4.3))
        horizon = min(eff_horizon_max, max(0.95, seg_dist + 0.35))
        if (params.mode_tag in ("GAP_REJOIN", "FLANK_SEPARATE") and world.raw_lidar_valid
                and not world.diagnostics.get("water_hazard_ahead")):
            # A long fixed-curvature arc can hit a wall after a bend even
            # when the next metre is clear. Recheck the short arc each tick.
            horizon = min(horizon, 1.25)
        n_pts = self.n_samples
        track_n = max(3, int(round(n_pts * min(1.0, 1.55 / max(horizon, 0.5)))))
        mid_idx = min(3, n_pts - 1)

        # Include a direct long-horizon gap-funnel curvature candidate so deep open corridors are ALWAYS selectable!
        gap_left = float(world.road.best_gap_left_rad)
        gap_depth = float(world.road.best_gap_depth_m)
        kappa_gap = float(np.clip(-2.0 * math.sin(gap_left) / max(1.6, min(4.2, gap_depth)), -1.50, 1.50))
        extra_k = [kappa_pp, self._prev_kappa, kappa_gap]
        if self._commit_kappa_target is not None:
            extra_k.append(float(self._commit_kappa_target))
        cand_kappas = np.unique(
            np.round(np.concatenate([_BASE_CURVATURES, extra_k]), 3)
        )

        # Pre-prepare spatial taboo points & SDF handle for fast vectorized multi-horizon evaluation
        taboo_pts = world.taboo_points if (taboo_weight > 0.01 and world.taboo_points) else ()
        sdf_grid = world.sdf_grid
        sdf_ok = (sdf_grid is not None and sdf_grid.size > 0)
        sdf_h, sdf_w = (sdf_grid.shape if sdf_ok else (0, 0))
        sdf_ox, sdf_oz = float(world.sdf_origin_x), float(world.sdf_origin_z)
        sdf_res = max(0.05, float(world.sdf_res_m))
        need_foresight = (
            world.road.ahead_deadend_risk > 0.18
            or ego.oscillation_score > 0.25
            or in_bypass
            or params.mode_tag in ("LONG_HORIZON_GAP_FORESIGHT", "ANTI_OSCILLATION_BREAKOUT")
        )
        gap_align_w = 5.5 if (world.road.ahead_deadend_risk > 0.30 or ego.oscillation_score > 0.32 or in_bypass) else (1.8 if is_coarse else 0.6)

        # Check whether the exact pure-pursuit route arc is clear of obstacles
        pp_f, pp_r = self._generate_arc_local(kappa_pp, horizon, n_pts)
        if len(obs_fr) > 0:
            pp_dists = np.hypot(pp_f[:, None] - obs_fr[None, :, 0], pp_r[:, None] - obs_fr[None, :, 1]) - obs_pad[None, :]
            pp_grazing = obs_d0 < hard_clear + 0.14
            if np.any(pp_grazing):
                pp_away = pp_grazing & (pp_dists[0] >= obs_d0 - 0.04) & (pp_dists[mid_idx] >= obs_d0 + 0.02)
                pp_eff = np.where(pp_away[None, :], np.maximum(pp_dists, hard_clear + 0.02), pp_dists)
            else:
                pp_eff = pp_dists
            pp_min_d = float(np.min(pp_eff))
        else:
            pp_min_d = 6.0
        route_clear = (pp_min_d >= comfort_clear) and (self._escape_timer <= 0.0)

        arc_records: list[dict[str, Any]] = []

        # Hard Traversable Corridor Constraint:
        # Honors mission_corridor_width_m & skill corridor_slack_m so coarse/waypoint-only corridors
        # let skills stay on real sidewalks while precise corridors still prevent wandering into roadways/canals!
        rejoining_route = world.sim_time < self._route_rejoin_until
        blocked_center = (
            (pp_min_d < hard_clear + 0.12)
            or (not rejoining_route and params.mode_tag in ("ANTI_FREEZE_RECOVERY", "SIDEWALK_CLUTTER_SLALOM", "WORK_ZONE_BYPASS"))
            or in_bypass
        )
        cur_abs_lat = abs(world.road.center_offset_m)
        crawl_detour = not rejoining_route and (
            in_bypass or ego.stuck_duration_s >= 2.2 or params.mode_tag == "ANTI_FREEZE_RECOVERY"
        )
        water_near = bool(world.diagnostics.get("water_hazard_ahead"))
        mission_half_w = max(0.72, 0.5 * world.road.mission_corridor_width_m)
        if is_coarse and not water_near:
            # U-shaped flat-bottom corridor: zero centerline pull inside `lat_allow` (`flat_deadband`),
            # smooth restoring force ONLY near the outer corridor boundary!
            corridor_w = 3.5 if route_clear else (2.5 if in_bypass else 3.0)
            hard_corridor_m = min(mission_half_w + 0.5, max(2.40, 1.85 + slack, abs(total_shift_r) + 0.75))
            if in_bypass:
                hard_corridor_m = min(mission_half_w + 0.75, max(hard_corridor_m, 2.75))
            lat_allow = min(hard_corridor_m - 0.15, max(flat_deadband, abs(total_shift_r) + 0.55))
            off_pen_w = 18.0 if in_bypass else (28.0 if blocked_center else 42.0)
        elif in_bypass and not water_near:
            corridor_w = 6.0
            hard_corridor_m = max(1.50, 1.15 + slack)
            lat_allow = 1.15
            off_pen_w = 60.0
        elif crawl_detour and not water_near:
            corridor_w = 10.0
            hard_corridor_m = max(1.25, 0.95 + slack)
            lat_allow = 0.90
            off_pen_w = 90.0
        else:
            corridor_w = 60.0 if route_clear else (10.0 if blocked_center else 30.0)
            base_hard = 1.08 if blocked_center else 0.78
            hard_corridor_m = min(1.55, base_hard + slack) if not water_near else 0.72
            lat_allow = min(hard_corridor_m - 0.12, max(0.22, abs(total_shift_r) + 0.16, (0.68 if blocked_center else 0.22) + slack * 0.5))
            off_pen_w = 105.0 if blocked_center else 220.0
        dk_pp_w = 4.2 if (route_clear and not is_coarse) else (0.5 if blocked_center else 1.8)

        grazing_mask = obs_d0 < hard_clear + 0.14 if len(obs_fr) > 0 else np.zeros(0, dtype=bool)
        min_d0 = float(np.min(obs_d0)) if len(obs_d0) > 0 else 6.0
        ground_risk = world.ground_risk if is_coarse and not at_final_goal else None

        for ci, kap in enumerate(cand_kappas):
            af, ar = self._generate_arc_local(float(kap), horizon, n_pts)
            moving_away = False
            if len(obs_fr) > 0:
                dists = np.hypot(af[:, None] - obs_fr[None, :, 0], ar[:, None] - obs_fr[None, :, 1]) - obs_pad[None, :]
                # An arc that smoothly pulls AWAY from a currently grazed flank wall is a valid escape!
                if np.any(grazing_mask):
                    away_ok = grazing_mask & (dists[0] >= obs_d0 - 0.04) & (dists[mid_idx] >= obs_d0 + 0.02)
                    eff_dists = np.where(away_ok[None, :], np.maximum(dists, hard_clear + 0.02), dists)
                    moving_away = bool(np.all(away_ok[grazing_mask]))
                else:
                    eff_dists = dists
                # Also mark parallel side wall points ahead as escapable if the arc widens clearance past mid_idx
                side_wall = (np.abs(obs_fr[:, 1]) >= 0.24) & (obs_fr[:, 0] > 0.0) & (dists[0] >= 0.25)
                if np.any(side_wall):
                    widening = side_wall & (dists[mid_idx] > dists[0] + 0.05) & (dists[-1] > hard_clear)
                    eff_dists = np.where(widening[None, :], np.maximum(eff_dists, hard_clear + 0.01), eff_dists)
                min_d = float(np.min(eff_dists))
                near_d = float(np.min(eff_dists[: max(3, n_pts // 2)]))
                mid_d = float(np.min(dists[mid_idx]))
                if mid_d > min_d0 + 0.03:
                    moving_away = True
            else:
                min_d = 6.0
                near_d = 6.0

            # Evaluate BOTH shifted tracking error AND true unshifted distance to reference route centerline!
            rdf = af[:track_n, None] - route_loc[None, :, 0]
            rdr_shift = ar[:track_n, None] - (route_loc[None, :, 1] + lattice_shift_r)
            rd2_shift = rdf * rdf + rdr_shift * rdr_shift
            nn_s = np.argmin(rd2_shift, axis=1)
            lat_errs = np.sqrt(rd2_shift[np.arange(track_n), nn_s])
            mean_lat = float(np.mean(lat_errs))
            end_lat = float(lat_errs[-1])

            rdr_raw = ar[:track_n, None] - route_loc[None, :, 1]
            rd2_raw = rdf * rdf + rdr_raw * rdr_raw
            nn_r = np.argmin(rd2_raw, axis=1)
            raw_lat_errs = np.sqrt(rd2_raw[np.arange(track_n), nn_r])
            max_raw_lat = float(np.max(raw_lat_errs))
            end_raw_lat = float(raw_lat_errs[-1])

            # Hard traversable corridor feasibility: never exit hard_corridor_m; if already outside,
            # pull back toward the reference route UNLESS inward is blocked by a building wall (allow parallel pass!).
            if cur_abs_lat <= hard_corridor_m:
                corridor_ok = (max_raw_lat <= hard_corridor_m)
            elif blocked_center and is_coarse:
                corridor_ok = (max_raw_lat <= cur_abs_lat + 0.14) and (end_raw_lat <= cur_abs_lat + 0.10)
            else:
                corridor_ok = (end_raw_lat <= cur_abs_lat - 0.02) and (max_raw_lat <= cur_abs_lat + 0.05)

            feasible = (min_d >= hard_clear) and corridor_ok

            off_sidewalk_pen = off_pen_w * max(0.0, max_raw_lat - lat_allow) ** 2
            if not corridor_ok:
                off_sidewalk_pen += 900.0 + 600.0 * max(0.0, max_raw_lat - hard_corridor_m)

            end_dist_la = math.hypot(af[-1] - la_f, ar[-1] - la_r_adj)
            dk = float(kap) - self._prev_kappa
            dk_pp = float(kap) - kappa_pp

            cost = off_sidewalk_pen
            if min_d < hard_clear:
                cost += 600.0 + max(0.0, hard_clear - min_d) * 500.0 + max(0.0, hard_clear - near_d) * 700.0

            cost += corridor_w * (0.45 * mean_lat ** 2 + 0.55 * end_lat ** 2) + 2.0 * end_dist_la + dk_pp_w * (dk_pp ** 2)
            if min_d < comfort_clear:
                margin_pen = (comfort_clear - min_d) / max(0.15, comfort_clear - hard_clear)
                cost += 4.2 * params.k_repulse * (margin_pen ** 2)

            # Temporal curvature hysteresis -> silky-smooth steering!
            cost += 0.22 * (float(kap) ** 2) + 2.2 * (dk ** 2)

            wx = ego.x + fx * af + rx * ar
            wz = ego.z + fz * af + rz * ar
            if world.curb_edge_fr is not None and not at_final_goal:
                # A curb below the horizontal scan can look like open space.
                # Rank safe arcs by clearance over just the observed horizon.
                nf, nr, distance = world.curb_edge_fr
                curb_margin = distance - (nf * af[:track_n] + nr * ar[:track_n])
                cost += 70.0 * float(np.mean(np.maximum(0., r_ego + .30 - curb_margin) ** 2))
            if params.mode_tag == "PREDICTIVE_PASS" and not at_final_goal and not in_bypass:
                # Rank arcs by the requested passage without relaxing any hard constraint.
                r = world.road
                lateral = r.center_offset_m + (wx - ego.x) * r.left_nx + (wz - ego.z) * r.left_nz
                last = min(n_pts - 1, round(2.4 * n_pts / horizon) - 1)
                cost += 2.0 * (float(lateral[last]) - params.lateral_bias) ** 2
            if passing_side and not at_final_goal:
                # Do not steer back into a stream of bicycles between riders.
                # Clearance and feasibility are still checked on every arc.
                r = world.road
                lateral = r.center_offset_m + (wx - ego.x) * r.left_nx + (wz - ego.z) * r.left_nz
                cost += 32. * float(np.mean(np.maximum(0., .58 - passing_side * lateral[:track_n]) ** 2))
            if ground_risk is not None:
                # A material edge can be clear in LiDAR. Score the arc and
                # its immediate continuation against the observed ground.
                end_yaw = ego.yaw + float(kap) * horizon
                footprint = ground_risk.sample(
                    np.append(wx, wx[-1] + 0.65 * math.sin(end_yaw)),
                    np.append(wz, wz[-1] - 0.65 * math.cos(end_yaw)),
                )
                cost += 18.0 * float(np.max(footprint)) + 12.0 * float(np.mean(footprint))

            # Long-horizon 2-stage continuation foresight (+1.6m and +3.2m beyond arc end in rolling SDF!)
            # Eliminates short-sighted walking straight into dead-end alcoves/planters/corners!
            if sdf_ok and not at_final_goal:
                end_yaw = ego.yaw + float(kap) * horizon
                efx, efz = math.sin(end_yaw), -math.cos(end_yaw)
                for ext_d, ext_w in ((1.55, 16.0), (3.10, 11.0)):
                    ex = float(wx[-1]) + efx * ext_d
                    ez = float(wz[-1]) + efz * ext_d
                    gx = int(math.floor((ex - sdf_ox) / sdf_res))
                    gz = int(math.floor((ez - sdf_oz) / sdf_res))
                    if 0 <= gx < sdf_w and 0 <= gz < sdf_h:
                        c_ext = float(sdf_grid[gz, gx])
                        if c_ext < r_ego + 0.28:
                            pen_f = (r_ego + 0.28 - c_ext) / max(0.20, r_ego + 0.28)
                            cost += ext_w * (pen_f ** 2) * (1.45 if need_foresight else 0.75)

            # Long-horizon LiDAR gap-funnel alignment (guides smoothly toward deep open corridor 5-12m ahead!)
            if need_foresight and gap_depth > 2.2 and not at_final_goal:
                arc_exit_left = -float(kap) * min(horizon, 2.2) * 0.65
                gap_diff = abs(arc_exit_left - gap_left)
                cost += gap_align_w * (gap_diff ** 2)

            # Spatial Taboo / Revisit Memory penalty: physically refuse to repeat dead-end bounce loops!
            if taboo_pts and not at_final_goal:
                mx, mz = float(wx[mid_idx]), float(wz[mid_idx])
                ex, ez = float(wx[-1]), float(wz[-1])
                for tx_p, tz_p, t_str in taboo_pts:
                    dm = math.hypot(mx - tx_p, mz - tz_p)
                    de = math.hypot(ex - tx_p, ez - tz_p)
                    d_min = min(dm, de)
                    if d_min < 1.55:
                        u = 1.0 - d_min / 1.55
                        cost += taboo_weight * t_str * 18.0 * (u * u)

            # Gentle consistency bias toward currently committed legal curvature (prevents jitter!)
            if self._commit_kappa_target is not None and world.sim_time < self._commit_until and feasible:
                cost += 0.95 * ((float(kap) - float(self._commit_kappa_target)) ** 2)

            arc_pts = [(ego.x, ego.z)] + [(float(x), float(z)) for x, z in zip(wx, wz)]
            arc_records.append(
                {
                    "kappa": float(kap),
                    "cost": cost,
                    "feasible": feasible,
                    "min_d": min_d,
                    "moving_away": moving_away,
                    "pts": arc_pts,
                }
            )

        # Constraints take precedence over the soft cost even when there is
        # only one feasible arc or exploration is disabled. With no feasible
        # arc, the braking and recovery logic still needs the least-cost one.
        legal_indices = [i for i, rec in enumerate(arc_records) if rec["feasible"]]
        best_idx = min(legal_indices or range(len(arc_records)), key=lambda i: arc_records[i]["cost"])
        if exp_temp > 0.01 and len(legal_indices) >= 2 and not at_final_goal:
            min_legal_c = min(arc_records[i]["cost"] for i in legal_indices)
            # Check whether our currently committed legal curvature is still feasible & competitive
            commit_still_ok = False
            if self._commit_kappa_target is not None and world.sim_time < self._commit_until and ego.oscillation_score < 0.42:
                best_c_match = min(legal_indices, key=lambda i: abs(arc_records[i]["kappa"] - float(self._commit_kappa_target)))
                if abs(arc_records[best_c_match]["kappa"] - float(self._commit_kappa_target)) < 0.22:
                    if arc_records[best_c_match]["cost"] <= min_legal_c + (2.5 + 8.0 * exp_temp):
                        commit_still_ok = True

            if not commit_still_ok:
                # Sample a fresh committed branch STRICTLY inside the near-optimal LEGAL manifold!
                # On clear curbless streets, keep everyday stochasticity gentle (|kap - kappa_pp| <= 0.14);
                # when avoiding clutter or breaking oscillation, explore the full strictly-legal manifold!
                legal_band = 0.75 + 7.5 * exp_temp
                free_explore = (not route_clear) or in_bypass or (ego.oscillation_score >= 0.28) or (exp_temp >= 0.25)
                pool = [
                    i for i in legal_indices
                    if arc_records[i]["cost"] <= min_legal_c + legal_band
                    and (free_explore or abs(arc_records[i]["kappa"] - kappa_pp) <= 0.14)
                ]
                if len(pool) >= 2:
                    tau = max(0.25, 2.6 * exp_temp)
                    logits = np.array([-(arc_records[i]["cost"] - min_legal_c) / tau for i in pool], dtype=np.float64)
                    logits -= np.max(logits)
                    probs = np.exp(logits)
                    probs /= float(np.sum(probs))
                    picked_idx = int(self._rng.choice(pool, p=probs))
                    self._commit_kappa_target = float(arc_records[picked_idx]["kappa"])
                    self._commit_until = world.sim_time + commit_s
                    best_idx = picked_idx
                else:
                    self._commit_kappa_target = float(arc_records[best_idx]["kappa"])
                    self._commit_until = world.sim_time + commit_s * 0.6

        chosen = arc_records[best_idx]
        best_clear = chosen["min_d"]
        best_feasible = chosen["feasible"]
        best_moving_away = chosen["moving_away"]
        best_kappa = chosen["kappa"]
        self._last_best_arc = chosen["pts"]

        step_vis = max(1, len(arc_records) // 10)
        self._last_candidate_arcs = [
            (bool(rec["feasible"]), bool(i == best_idx), rec["pts"])
            for i, rec in enumerate(arc_records)
            if (i % step_vis == 0) or (i == best_idx)
        ]

        # 5. Smooth curvature filter
        alpha_k = 0.50 if best_feasible else 0.68
        smooth_kappa = (1.0 - alpha_k) * self._prev_kappa + alpha_k * best_kappa
        self._prev_kappa = smooth_kappa

        # 6. Continuous Smooth Velocity Profiling (NO jerky brake slams!)
        v_target = params.v_max
        # (a) Curvature comfort speed
        v_target = min(v_target, params.v_max / (1.0 + 1.10 * abs(smooth_kappa)))
        # (b) Approach active route vertex smoothly before sharp turns
        if seg_dist < 2.2 and world.road.next_turn_dist_m < 3.0 and abs(world.road.next_turn_angle_rad) > 0.35:
            v_target = min(v_target, max(0.36, 0.28 + 0.25 * seg_dist))
        # (c) Smooth terminal deceleration to final goal
        if world.goal.checkpoints_remaining == 0 and world.goal.dist_m < 2.4:
            v_target = min(v_target, max(0.28, world.goal.dist_m * 0.42))
        # (d) Traffic gate smooth braking ramp: ramp smoothly down to 0.36m/s creep until full_stop_hold triggers at curb
        if params.stop_line_active and -0.4 < params.stop_line_dist_m < 8.5:
            min_creep = 0.0 if params.full_stop_hold else 0.36
            v_target = min(v_target, max(min_creep, (params.stop_line_dist_m - 1.1) * 0.24))
        # (e) Speed scaling along the CHOSEN curved arc clearance:
        # When `best_feasible` is True, the chosen curved arc ALREADY guarantees `min_d >= hard_clear` along
        # the full curve — only hard-stop for an obstacle directly inside the narrow nose bumper!
        if in_bypass:
            v_target = min(v_target, 0.58)
        narrow_nose_clear = 9.0
        if len(obs_fr) > 0:
            in_nose = (obs_fr[:, 0] > 0.28) & (np.abs(obs_fr[:, 1]) <= max(0.28, r_ego * 0.70))
            if np.any(in_nose):
                narrow_nose_clear = float(np.min(obs_fr[in_nose, 0]))
        nose_stop_thresh = (r_ego + 0.14) if best_feasible else (r_ego + 0.22)
        if narrow_nose_clear < nose_stop_thresh and not best_moving_away:
            v_target = 0.0
        elif not best_feasible:
            if best_moving_away and best_clear >= 0.30:
                v_target = min(v_target, 0.42 if in_bypass else 0.32)
            else:
                v_target = 0.0
        elif best_clear < comfort_clear:
            clear_frac = float(np.clip((best_clear - hard_clear) / max(0.15, comfort_clear - hard_clear), 0.38 if in_bypass else 0.28, 1.0))
            v_target = min(v_target, params.v_max * clear_frac)
        if in_bypass and v_target > 0.05:
            v_target = max(v_target, 0.38)

        # If blocked nose-first by static clutter (no close moving human) with v_target == 0,
        # pivot smoothly in place with a committed direction latch toward the deepest long-horizon gap!
        if v_target < 0.04 and narrow_nose_clear < r_ego + 0.42 and not human_near:
            if not (world.sim_time < self._pivot_latch_until and abs(self._pivot_latch_sign) > 0.5):
                l_sc = 0.9 * world.road.long_clear_left_m + 0.6 * world.road.front_left_clear_m - (2.8 if world.road.veh_lane_side > 0.5 else 0.0)
                r_sc = 0.9 * world.road.long_clear_right_m + 0.6 * world.road.front_right_clear_m - (2.8 if world.road.veh_lane_side < -0.5 else 0.0)
                if abs(l_sc - r_sc) < 0.5:
                    l_sc += float(self._rng.normal(0.0, 0.35))
                self._pivot_latch_sign = -0.62 if l_sc >= r_sc else 0.62
                self._pivot_latch_until = world.sim_time + max(1.1, commit_s)
            turn_sign = self._pivot_latch_sign
            self._prev_turn_cmd += float(np.clip(turn_sign - self._prev_turn_cmd, -2.2 * dt, 2.2 * dt))
            self._prev_v_cmd = max(0.0, self._prev_v_cmd - 2.0 * dt)
            return ActionCommand(throttle=0.0, turn=self._prev_turn_cmd, brake=False), self._last_best_arc

        # Smooth acceleration up, crisp responsive deceleration down (prevents late braking!)
        if abs(v_target - self._prev_v_cmd) < 0.06 and v_target > 0.15:
            v_target = self._prev_v_cmd
        max_dv_up = 0.65 * dt
        max_dv_dn = 2.40 * dt
        v_cmd = self._prev_v_cmd + float(np.clip(v_target - self._prev_v_cmd, -max_dv_dn, max_dv_up))
        v_cmd = max(0.0, v_cmd)
        self._prev_v_cmd = v_cmd

        # 7. Smooth steering rate tracking
        eff_v = max(v_cmd, 0.42)
        omega_des = smooth_kappa * eff_v
        # Add subtle direct heading error feedback on straight segments so |d_lat| stays < 0.08m
        if route_clear:
            omega_des = 0.72 * omega_des + 0.28 * float(np.clip(bearing_la * 1.4, -1.2, 1.2))
        omega_cmd = omega_des - 0.14 * (ego.yaw_rate - omega_des)
        raw_turn = float(np.clip(omega_cmd / max(0.5, ego.robot_max_turn), -1.0, 1.0))
        max_dturn = 2.6 * dt
        turn_cmd = self._prev_turn_cmd + float(np.clip(raw_turn - self._prev_turn_cmd, -max_dturn, max_dturn))
        self._prev_turn_cmd = turn_cmd

        # Engage brake ONLY when essentially stopped (avoids acceleration step jumps!)
        if v_cmd < 0.04 and abs(ego.speed) < 0.16:
            return ActionCommand(throttle=0.0, turn=turn_cmd, brake=True), self._last_best_arc

        eff_max_v = max(0.65, ego.robot_max_speed * float(np.clip(ego.traction_est, 0.75, 1.05)))
        throttle_cmd = float(np.clip(v_cmd / eff_max_v, 0.0, 1.0))
        return ActionCommand(throttle=throttle_cmd, turn=turn_cmd, brake=False), self._last_best_arc

    @property
    def last_candidate_arcs(self) -> list[dict[str, Any]]:
        return [
            {
                "feasible": feasible,
                "selected": selected,
                "pts": [[round(float(x), 2), round(float(z), 2)] for x, z in points[::2]],
            }
            for feasible, selected, points in self._last_candidate_arcs
        ]
