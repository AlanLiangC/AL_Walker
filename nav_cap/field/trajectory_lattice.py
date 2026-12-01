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


class SmoothTrajectoryLatticePlanner:
    """Route-first receding-horizon smooth arc lattice with LiDAR+Depth fusion."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.horizon_m = float(cfg.get("horizon_m", 2.4))
        self.n_samples = int(cfg.get("lattice_samples", 12))
        self.reset()

    def reset(self) -> None:
        self._prev_kappa = 0.0
        self._prev_v_cmd = 0.0
        self._prev_turn_cmd = 0.0
        self._lat_integral = 0.0
        self._escape_timer = 0.0
        self._escape_side = 0.0
        self._last_best_arc: list[tuple[float, float]] = []
        self._last_candidate_arcs: list[dict[str, Any]] = []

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
            extra = 0.36 if ag.agent_type == "PED" else (0.46 if ag.agent_type == "BIKE" else 0.60)
            for t_pred in (0.0, 0.45, 0.95):
                px = ag.x + ag.vx * t_pred - ego.x
                pz = ag.z + ag.vz * t_pred - ego.z
                lf = px * fx + pz * fz
                lr = px * rx + pz * rz
                if -0.2 < lf < 6.5 and abs(lr) < 4.0:
                    dyn_pts.append([lf, lr])
                    dyn_pads.append(extra)

        # 3b. Emergent Social Group Hull capsules (prevents cutting between chatting/co-moving pairs!)
        for grp in world.groups:
            if grp.dist_m > 6.5:
                continue
            for frac in (0.0, 0.5, 1.0):
                gx = grp.ax + frac * (grp.bx - grp.ax) - ego.x
                gz = grp.az + frac * (grp.bz - grp.az) - ego.z
                lf = gx * fx + gz * fz
                lr = gx * rx + gz * rz
                if 0.0 < lf < 6.0 and abs(lr) < 3.5:
                    dyn_pts.append([lf, lr])
                    dyn_pads.append(0.42)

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

    def compute_action(
        self,
        world: WorldState,
        params: FieldParams,
    ) -> tuple[ActionCommand, list[tuple[float, float]]]:
        ego = world.ego
        dt = max(0.02, world.step_dt)
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        rx, rz = math.cos(ego.yaw), math.sin(ego.yaw)

        # 1. Explicit traffic/yield hold (crisp smooth ramp down to stop cleanly before pedestrians/lines)
        if params.full_stop_hold or params.yield_wait or params.v_max < 0.04:
            self._prev_v_cmd = max(0.0, self._prev_v_cmd - 2.35 * dt)
            stop_now = self._prev_v_cmd < 0.06 and abs(ego.speed) < 0.22
            self._last_best_arc = [(ego.x, ego.z)]
            self._last_candidate_arcs = []
            self._prev_turn_cmd *= 0.6
            thr = 0.0 if stop_now else float(np.clip(self._prev_v_cmd / max(0.65, ego.robot_max_speed), 0.0, 1.0))
            return ActionCommand(throttle=thr, turn=self._prev_turn_cmd, brake=stop_now), self._last_best_arc

        # 2. Controlled reverse escape ONLY on prolonged genuine deadlock (with latched bypass commitment!)
        if params.reverse_escape:
            self._escape_timer = max(self._escape_timer, 1.35)
            if abs(self._escape_side) < 0.1:
                # Prefer bounded sidewalk clearance (1.0..5.0m) over open roadway (>5.5m) when possible
                lc, rc = world.road.left_clear_m, world.road.right_clear_m
                if 1.1 <= lc <= 5.0 and rc > 5.5:
                    self._escape_side = 1.0  # left
                elif 1.1 <= rc <= 5.0 and lc > 5.5:
                    self._escape_side = -1.0  # right
                else:
                    self._escape_side = 1.0 if lc >= rc else -1.0
        if self._escape_timer > 0.0:
            self._escape_timer = max(0.0, self._escape_timer - dt)
            if self._escape_timer > 0.45 and (params.reverse_escape or world.road.front_clear_m < 0.85):
                self._prev_v_cmd = max(-0.28, self._prev_v_cmd - 1.1 * dt)
                # While reversing, turn opposite to escape_side so nose points into escape_side
                turn_dir = 0.42 * self._escape_side
                self._prev_turn_cmd = 0.65 * self._prev_turn_cmd + 0.35 * turn_dir
                self._last_best_arc = [(ego.x, ego.z)]
                self._last_candidate_arcs = []
                return ActionCommand(throttle=-0.30, turn=self._prev_turn_cmd, brake=False), self._last_best_arc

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
        at_final_goal = (world.goal.checkpoints_remaining == 0 and world.goal.dist_m < 1.8)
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

        # Allow gentle sidewalk-safe social/work-zone lateral glide (capped at ±0.35m)
        social_shift_r = 0.0
        if (
            not at_final_goal
            and params.mode_tag in ("FRONT_SOCIAL_COURTESY", "FRONT_CLUSTER_DETOUR", "WORK_ZONE_BYPASS")
            and abs(params.lateral_bias) > 0.03
        ):
            # lateral_bias is +LEFT, so right-frame shift is -lateral_bias
            cand_r = float(np.clip(-params.lateral_bias, -0.35, 0.35))
            # Never glide into an open roadway void (>5.5m) or a tight wall (<0.95m)
            if cand_r < 0.0 and lc > 1.05:
                social_shift_r = cand_r
            elif cand_r > 0.0 and rc > 1.05:
                social_shift_r = cand_r

        total_shift_r = float(np.clip(wall_cushion_r + social_shift_r, -0.48, 0.48))

        if at_final_goal:
            la_r_adj = la_r
        elif self._escape_timer > 0.0:
            la_r_adj = la_r - 0.65 * self._escape_side
        elif params.mode_tag == "ANTI_FREEZE_RECOVERY":
            la_r_adj = la_r + float(np.clip(-params.lateral_bias, -0.55, 0.55))
        else:
            la_r_adj = la_r + total_shift_r

        bearing_la = math.atan2(la_r_adj, la_f)
        # Smooth pivot ONLY when sharply misaligned with active segment (relaxed near final goal to avoid finish-line spin)
        pivot_thresh = 1.05 if at_final_goal else (0.60 if seg_dist < 1.2 else 0.90)
        if abs(bearing_la) > pivot_thresh or (la_f < 0.05 and seg_dist > 0.35 and not at_final_goal):
            target_turn = float(np.clip(bearing_la * 1.15, -0.78, 0.78))
            self._prev_turn_cmd += float(np.clip(target_turn - self._prev_turn_cmd, -2.2 * dt, 2.2 * dt))
            self._prev_v_cmd = max(0.0, self._prev_v_cmd - 1.35 * dt)
            stop_now = self._prev_v_cmd < 0.05 and abs(ego.speed) < 0.16
            thr = 0.0 if stop_now else float(np.clip(self._prev_v_cmd / max(0.65, ego.robot_max_speed), 0.0, 1.0))
            self._last_best_arc = [(ego.x, ego.z)]
            self._last_candidate_arcs = []
            return ActionCommand(throttle=thr, turn=self._prev_turn_cmd, brake=stop_now), self._last_best_arc

        # Pure-pursuit + Stanley + Anti-windup Integral Trim (cancels domain.yawBias & cross-wind steady-state drift!)
        target_lat_err = world.road.center_offset_m + total_shift_r
        if abs(ego.speed) > 0.20 and abs(target_lat_err) < 0.9:
            self._lat_integral = float(np.clip(self._lat_integral + target_lat_err * dt, -0.45, 0.45))
        l2 = la_f * la_f + la_r_adj * la_r_adj
        stanley_corr = math.atan2(1.35 * target_lat_err + 0.45 * self._lat_integral, max(0.42, abs(ego.speed) + 0.32))
        kappa_pp = float(np.clip(2.0 * la_r_adj / max(0.22, l2) + 0.78 * stanley_corr, -1.6, 1.6))

        # 4. Evaluate smooth curvature lattice against fused 2D LiDAR + 3D Metric Depth
        obs_fr, obs_pad = self._extract_local_obstacles(world)
        # Ignore obstacle hits strictly behind our rear axle so trailing walls never block forward progress
        if len(obs_fr) > 0:
            ahead_mask = obs_fr[:, 0] > -0.08
            obs_fr = obs_fr[ahead_mask]
            obs_pad = obs_pad[ahead_mask]
        obs_d0 = np.hypot(obs_fr[:, 0], obs_fr[:, 1]) - obs_pad if len(obs_fr) > 0 else np.zeros(0, dtype=np.float64)

        r_ego = ego.robot_radius
        # Match CityNav's physical collision circle (r_ego + 0.14m = 0.60m for go2) so corners never clip walls,
        # while grazing/side-wall escape below still lets the robot glide cleanly away from a tight spawn wall!
        hard_clear = r_ego + 0.14
        comfort_clear = r_ego + float(np.clip(params.social_radius * 0.42, 0.36, 0.68))

        horizon = min(self.horizon_m, max(0.95, seg_dist + 0.25))
        n_pts = self.n_samples
        track_n = max(3, int(round(n_pts * min(1.0, 1.35 / max(horizon, 0.5)))))
        mid_idx = min(3, n_pts - 1)
        cand_kappas = np.unique(
            np.round(np.concatenate([_BASE_CURVATURES, [kappa_pp, self._prev_kappa]]), 3)
        )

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

        best_cost = float("inf")
        best_idx = 0
        best_clear = 5.0
        best_feasible = False
        best_moving_away = False
        arc_records: list[dict[str, Any]] = []

        # When centerline is clear, lock tightly onto verified sidewalk centerline.
        # When centerline is physically blocked (or recovery/bypass), allow smooth detour up to 0.56m!
        blocked_center = (
            (pp_min_d < hard_clear + 0.12)
            or (params.mode_tag == "ANTI_FREEZE_RECOVERY")
            or (self._escape_timer > 0.0)
        )
        corridor_w = 55.0 if route_clear else (5.0 if blocked_center else 26.0)
        cur_abs_lat = abs(world.road.center_offset_m)
        base_lat_allow = 0.62 if blocked_center else max(0.16, abs(total_shift_r) + 0.12)
        # Never penalize returning toward the centerline from a current lateral offset!
        lat_allow = max(base_lat_allow, cur_abs_lat + 0.02)
        off_pen_w = 45.0 if blocked_center else 180.0
        dk_pp_w = 5.5 if route_clear else (0.6 if blocked_center else 2.0)

        grazing_mask = obs_d0 < hard_clear + 0.14 if len(obs_fr) > 0 else np.zeros(0, dtype=bool)
        min_d0 = float(np.min(obs_d0)) if len(obs_d0) > 0 else 6.0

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

            feasible = (min_d >= hard_clear)

            # Evaluate lateral deviation over near tracking horizon (1.35m) so returning arcs aren't
            # falsely penalized for constant-curvature overshoot past the centerline at 2.4m!
            rdf = af[:track_n, None] - route_loc[None, :, 0]
            rdr = ar[:track_n, None] - (route_loc[None, :, 1] + total_shift_r)
            rd2 = rdf * rdf + rdr * rdr
            nn = np.argmin(rd2, axis=1)
            lat_errs = np.sqrt(rd2[np.arange(track_n), nn])
            mean_lat = float(np.mean(lat_errs))
            end_lat = float(lat_errs[-1])
            max_lat = float(np.max(lat_errs))

            off_sidewalk_pen = off_pen_w * max(0.0, max_lat - lat_allow) ** 2

            end_dist_la = math.hypot(af[-1] - la_f, ar[-1] - la_r_adj)
            dk = float(kap) - self._prev_kappa
            dk_pp = float(kap) - kappa_pp

            cost = off_sidewalk_pen
            if not feasible:
                cost += 600.0 + max(0.0, hard_clear - min_d) * 500.0 + max(0.0, hard_clear - near_d) * 700.0

            cost += corridor_w * (0.45 * mean_lat ** 2 + 0.55 * end_lat ** 2) + 2.0 * end_dist_la + dk_pp_w * (dk_pp ** 2)
            if min_d < comfort_clear:
                margin_pen = (comfort_clear - min_d) / max(0.15, comfort_clear - hard_clear)
                cost += 4.2 * params.k_repulse * (margin_pen ** 2)

            # Temporal curvature hysteresis -> silky-smooth steering!
            cost += 0.22 * (float(kap) ** 2) + 2.2 * (dk ** 2)

            wx = ego.x + fx * af + rx * ar
            wz = ego.z + fz * af + rz * ar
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
            if cost < best_cost:
                best_cost = cost
                best_idx = ci
                best_clear = min_d
                best_feasible = feasible
                best_moving_away = moving_away

        chosen = arc_records[best_idx]
        best_kappa = chosen["kappa"]
        self._last_best_arc = chosen["pts"]

        step_vis = max(1, len(arc_records) // 10)
        self._last_candidate_arcs = [
            {
                "feasible": bool(rec["feasible"]),
                "selected": bool(i == best_idx),
                "pts": [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in rec["pts"][::2]],
            }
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
        # (d) Traffic gate smooth braking ramp
        if params.stop_line_active and -0.4 < params.stop_line_dist_m < 6.0:
            v_target = min(v_target, max(0.0, (params.stop_line_dist_m - 0.9) * 0.25))
        # (e) Speed scaling along the CHOSEN curved arc clearance (use true front bumper half-width so side walls don't freeze start!)
        front_obs_clear = self._front_corridor_clearance(obs_fr, obs_pad, max(0.28, r_ego * 0.72))
        if front_obs_clear < r_ego + 0.22 and not best_moving_away:
            v_target = 0.0
        elif not best_feasible:
            if best_moving_away and best_clear >= 0.28:
                v_target = min(v_target, 0.30)
            else:
                v_target = 0.0
        elif best_clear < comfort_clear:
            clear_frac = float(np.clip((best_clear - hard_clear) / max(0.15, comfort_clear - hard_clear), 0.30, 1.0))
            v_target = min(v_target, params.v_max * clear_frac)

        # Smooth velocity deadband + gentle rate limit -> silky low jerk even at 10Hz!
        if abs(v_target - self._prev_v_cmd) < 0.08 and v_target > 0.15:
            v_target = self._prev_v_cmd
        max_dv_up = 0.55 * dt
        max_dv_dn = 0.88 * dt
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
        return self._last_candidate_arcs
