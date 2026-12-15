"""Physical LocalManifoldSkill: Corner-Safe Route Spline + Rolling LiDAR EDT-SDF.

Builds:
  1. Corner-safe arc-length-parameterized manifold from sparse `mission.route`
     (respects ordered `mission.checkpoints` and avoids cutting 90-deg corners
     into roadways or corner buildings).
  2. Ego-centered rolling static occupancy grid + exact Euclidean Distance
     Transform (EDT-SDF) and its gradient strictly from 2D LiDAR scans.
  3. Corridor clearance (left/right/front) and sharp occlusion-edge detection
     for blind-corner pedestrian emergence protection.
"""
from __future__ import annotations

from collections import deque
import math
from typing import Any

import numpy as np
from scipy.ndimage import distance_transform_edt

from nav_cap.perception.state_estimator import heading_xz, wrap_angle
from nav_cap.types import EgoState, NavGoal, RawSensorBundle, RoadGeometry, TrackedAgent


def build_corner_safe_manifold(route: np.ndarray, fillet_radius: float = 0.28, step_m: float = 0.30) -> np.ndarray:
    """Convert a sparse XZ polyline into dense (S, 8) manifold samples:
    columns: [x, z, tx, tz, left_nx, left_nz, s, kappa].

    Uses bounded circular corner fillets rather than unconstrained Catmull-Rom
    splines so 90-degree sidewalk corners never cut into vehicle lanes or walls.
    """
    pts = np.asarray(route, dtype=np.float64).reshape(-1, 2)
    # Deduplicate near-identical consecutive waypoints
    clean = [pts[0]]
    for p in pts[1:]:
        if np.linalg.norm(p - clean[-1]) > 0.05:
            clean.append(p)
    if len(clean) < 2:
        p0 = clean[0] if clean else np.zeros(2)
        return np.array([[p0[0], p0[1], 0.0, -1.0, -1.0, 0.0, 0.0, 0.0]], dtype=np.float32)

    poly = [clean[0]]
    n = len(clean)
    for i in range(1, n - 1):
        p_prev, p_curr, p_next = clean[i - 1], clean[i], clean[i + 1]
        v_in = p_curr - p_prev
        v_out = p_next - p_curr
        l_in = float(np.linalg.norm(v_in))
        l_out = float(np.linalg.norm(v_out))
        if l_in < 1e-3 or l_out < 1e-3:
            continue
        u_in = v_in / l_in
        u_out = v_out / l_out
        cos_a = float(np.clip(np.dot(u_in, u_out), -1.0, 1.0))
        turn_angle = math.acos(cos_a)
        if turn_angle < 0.12:
            poly.append(p_curr)
            continue
        # Bound fillet trim so it never exceeds 35% of either adjacent segment
        trim = min(fillet_radius * math.tan(min(turn_angle * 0.5, 1.35)), 0.35 * l_in, 0.35 * l_out, 1.1)
        p_a = p_curr - u_in * trim
        p_b = p_curr + u_out * trim
        # Quadratic Bezier corner blend strictly inside convex corner triangle (no overshoot!)
        for k in range(5):
            t = k / 4.0
            q = (1 - t) ** 2 * p_a + 2 * (1 - t) * t * p_curr + t ** 2 * p_b
            poly.append(q)
    poly.append(clean[-1])

    # Uniform arc-length resampling
    raw = [poly[0]]
    for a, b in zip(poly[:-1], poly[1:]):
        seg_len = float(np.linalg.norm(b - a))
        if seg_len < 1e-4:
            continue
        n_sub = max(1, int(math.ceil(seg_len / step_m)))
        for k in range(1, n_sub + 1):
            raw.append(a + (b - a) * (k / n_sub))
    arr = np.asarray(raw, dtype=np.float64)
    m = len(arr)

    s_vals = np.zeros(m, dtype=np.float64)
    if m > 1:
        ds_seg = np.linalg.norm(arr[1:] - arr[:-1], axis=1)
        s_vals[1:] = np.cumsum(ds_seg)

    tx = np.zeros(m, dtype=np.float64)
    tz = np.zeros(m, dtype=np.float64)
    for i in range(m):
        i0 = max(0, i - 1)
        i1 = min(m - 1, i + 1)
        dx = arr[i1, 0] - arr[i0, 0]
        dz = arr[i1, 1] - arr[i0, 1]
        norm = math.hypot(dx, dz) or 1.0
        tx[i] = dx / norm
        tz[i] = dz / norm

    # Left normal in CityNav XZ (+X right, -Z forward => left of (0,-1) is (-1,0) = (tz, -tx))
    lnx = tz
    lnz = -tx

    kappa = np.zeros(m, dtype=np.float64)
    for i in range(m):
        i0 = max(0, i - 2)
        i1 = min(m - 1, i + 2)
        ds = max(1e-3, s_vals[i1] - s_vals[i0])
        kappa[i] = math.hypot(tx[i1] - tx[i0], tz[i1] - tz[i0]) / ds

    return np.column_stack([arr[:, 0], arr[:, 1], tx, tz, lnx, lnz, s_vals, kappa]).astype(np.float32)


def _street_corners(points: np.ndarray, yaw: float, corridor: np.ndarray | None = None) -> np.ndarray:
    """Infer missing elbows on a sparse rectilinear street grid.

    Use the initial heading once. After a landmark, approach the next
    block transversely before following the long side of the block.
    Keep oblique routes unchanged when there is no grid evidence.
    """
    if len(points) < 2:
        return points
    heading = (math.sin(yaw), -math.cos(yaw))
    axis = int(abs(heading[1]) > abs(heading[0]))
    if abs(heading[1 - axis]) > .20:
        return points
    result = [points[0]]
    for i, (a, b) in enumerate(zip(points, points[1:])):
        delta = b - a
        length = np.abs(delta)
        main = int(length[1] > length[0])
        first = axis if i == 0 else 1 - axis
        # A diagonal street can be a genuine single leg. After the
        # initial heading cue, retain it when the public corridor and
        # landmark path agree on both endpoints and travel direction.
        if i and corridor is not None and len(corridor) == len(points):
            c, d = corridor[i:i + 2]
            if (max(math.dist(a, c), math.dist(b, d)) < 3.5
                    and float(delta @ (d - c)) > .96 * math.dist(a, b) * math.dist(c, d)):
                axis = main
                result.append(b)
                continue
        # Only infer a full block, never bend a nearly straight sidewalk.
        if (min(length) >= 3.5 and max(length) >= 9.
                and (i > 0 or delta[first] * heading[first] > 0)
                and (first != main or length[1 - main] > .28 * length[main])):
            elbow = a.copy()
            elbow[first] = b[first]
            result.append(elbow)
            axis = 1 - first
        else:
            axis = main
        result.append(b)
    return np.asarray(result, dtype=np.float32)


class LocalManifoldSkill:
    """Maintains active route manifold + rolling ego-centered LiDAR EDT-SDF."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.grid_size_m = float(cfg.get("grid_size_m", 22.0))
        self.grid_res_m = float(cfg.get("grid_res_m", 0.15))
        self.grid_n = int(round(self.grid_size_m / self.grid_res_m))
        if self.grid_n % 2 == 0:
            self.grid_n += 1
        self.static_decay = float(cfg.get("static_decay", 0.92))
        self.static_hit_inc = float(cfg.get("static_hit_inc", 0.35))
        self.static_free_dec = float(cfg.get("static_free_dec", 0.14))
        self.prefer_public_landmark_route = bool(cfg.get("prefer_public_landmark_route", False))
        self.reset()

    def reset(self) -> None:
        self._route_sig: tuple[bytes, bytes] | None = None
        self._sparse_key: tuple[bytes, bytes] | None = None
        self._street_route: np.ndarray | None = None
        self._manifold: np.ndarray | None = None
        self._raw_route: np.ndarray = np.zeros((0, 2), dtype=np.float32)
        self._active_wp_idx: int = 1
        self._macro_wps: np.ndarray = np.zeros((0, 2), dtype=np.float32)
        self._macro_wp_idx: int = 1
        self._cp_s: list[float] = []
        self._last_s_idx: int = 0
        self._exit_floor = 0.
        self._exit_until = -1.
        # World-aligned rolling occupancy log-odds / persistence grid
        self._occ_grid = np.zeros((self.grid_n, self.grid_n), dtype=np.float32)
        self._origin_ix = 0
        self._origin_iz = 0
        self._grid_initialized = False
        self._sdf_grid = np.full((self.grid_n, self.grid_n), 5.0, dtype=np.float32)
        self._sdf_gx = np.zeros((self.grid_n, self.grid_n), dtype=np.float32)
        self._sdf_gz = np.zeros((self.grid_n, self.grid_n), dtype=np.float32)
        # Pure-sensor memory of observed moving motor-vehicle lane positions (x, z, vx, vz, sim_time)
        self._veh_pts: deque[tuple[float, float, float, float, float]] = deque(maxlen=96)
        # Spatial Taboo / dead-end revisit memory: [(wx, wz, strength, sim_time), ...]
        self._taboo_anchors: list[list[float]] = []

    def _ensure_manifold(self, route: np.ndarray, checkpoints: np.ndarray) -> np.ndarray:
        sig = (route.tobytes(), checkpoints.tobytes())
        if self._manifold is None or self._route_sig != sig:
            self._manifold = build_corner_safe_manifold(route, fillet_radius=0.14, step_m=0.25)
            self._raw_route = np.asarray(route, dtype=np.float32).reshape(-1, 2)
            self._active_wp_idx = min(1, max(0, len(self._raw_route) - 1))
            self._route_sig = sig
            self._last_s_idx = 0
            self._exit_floor = 0.
            self._exit_until = -1.
            self._cp_s = []
            for cp in checkpoints:
                d2 = (self._manifold[:, 0] - cp[0]) ** 2 + (self._manifold[:, 1] - cp[1]) ** 2
                self._cp_s.append(float(self._manifold[int(np.argmin(d2)), 6]))
        return self._manifold

    def _shift_grid(self, ego_x: float, ego_z: float) -> None:
        half = self.grid_n // 2
        target_ix = int(math.floor(ego_x / self.grid_res_m)) - half
        target_iz = int(math.floor(ego_z / self.grid_res_m)) - half
        if not self._grid_initialized:
            self._origin_ix = target_ix
            self._origin_iz = target_iz
            self._occ_grid.fill(0.0)
            self._grid_initialized = True
            return
        dx = target_ix - self._origin_ix
        dz = target_iz - self._origin_iz
        if dx == 0 and dz == 0:
            return
        if abs(dx) >= self.grid_n or abs(dz) >= self.grid_n:
            self._occ_grid.fill(0.0)
        else:
            new_grid = np.zeros_like(self._occ_grid)
            src_x0 = max(0, dx)
            src_x1 = min(self.grid_n, self.grid_n + dx)
            src_z0 = max(0, dz)
            src_z1 = min(self.grid_n, self.grid_n + dz)
            dst_x0 = max(0, -dx)
            dst_x1 = dst_x0 + (src_x1 - src_x0)
            dst_z0 = max(0, -dz)
            dst_z1 = dst_z0 + (src_z1 - src_z0)
            new_grid[dst_z0:dst_z1, dst_x0:dst_x1] = self._occ_grid[src_z0:src_z1, src_x0:src_x1]
            self._occ_grid = new_grid
        self._origin_ix = target_ix
        self._origin_iz = target_iz

    def _update_sdf(self, ego: EgoState, obs: RawSensorBundle) -> None:
        self._shift_grid(ego.x, ego.z)
        self._occ_grid *= self.static_decay

        if obs.lidar_valid and len(obs.lidar_ranges) > 0:
            ranges = obs.lidar_ranges
            n = len(ranges)
            angles = obs.lidar_angle_min + np.arange(n, dtype=np.float32) * obs.lidar_angle_step
            fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
            rx, rz = math.cos(ego.yaw), math.sin(ego.yaw)
            sx = ego.x + fx * obs.lidar_forward_offset
            sz = ego.z + fz * obs.lidar_forward_offset

            cos_a = np.cos(angles)
            sin_a = np.sin(angles)
            dir_x = fx * cos_a + rx * sin_a
            dir_z = fz * cos_a + rz * sin_a

            # Clear free space along rays (coarse 3-sample clearing for speed)
            capped_r = np.minimum(ranges, min(obs.lidar_max_range, self.grid_size_m * 0.48))
            for frac in (0.35, 0.65, 0.85):
                px = sx + dir_x * (capped_r * frac)
                pz = sz + dir_z * (capped_r * frac)
                gx = np.floor(px / self.grid_res_m).astype(np.int32) - self._origin_ix
                gz = np.floor(pz / self.grid_res_m).astype(np.int32) - self._origin_iz
                inside = (gx >= 0) & (gx < self.grid_n) & (gz >= 0) & (gz < self.grid_n)
                self._occ_grid[gz[inside], gx[inside]] = np.maximum(
                    0.0, self._occ_grid[gz[inside], gx[inside]] - self.static_free_dec
                )

            # Mark valid hits
            hit_mask = np.isfinite(ranges) & (ranges > 0.12) & (ranges < obs.lidar_max_range * 0.96)
            if np.any(hit_mask):
                hx = sx + dir_x[hit_mask] * ranges[hit_mask]
                hz = sz + dir_z[hit_mask] * ranges[hit_mask]
                gx = np.floor(hx / self.grid_res_m).astype(np.int32) - self._origin_ix
                gz = np.floor(hz / self.grid_res_m).astype(np.int32) - self._origin_iz
                inside = (gx >= 0) & (gx < self.grid_n) & (gz >= 0) & (gz < self.grid_n)
                self._occ_grid[gz[inside], gx[inside]] = np.minimum(
                    1.0, self._occ_grid[gz[inside], gx[inside]] + self.static_hit_inc
                )

        # Threshold persistent static obstacles (>= 0.48) vs transient dynamic movers
        free_mask = self._occ_grid < 0.48
        # Always keep robot's own footprint center free to avoid self-trapping
        ego_gx = int(math.floor(ego.x / self.grid_res_m)) - self._origin_ix
        ego_gz = int(math.floor(ego.z / self.grid_res_m)) - self._origin_iz
        if 1 <= ego_gx < self.grid_n - 1 and 1 <= ego_gz < self.grid_n - 1:
            free_mask[ego_gz - 1 : ego_gz + 2, ego_gx - 1 : ego_gx + 2] = True

        sdf_cells = distance_transform_edt(free_mask).astype(np.float32)
        self._sdf_grid = sdf_cells * self.grid_res_m
        # Central-difference gradient pointing AWAY from obstacles (+grad SDF)
        dz_g, dx_g = np.gradient(self._sdf_grid, self.grid_res_m)
        norm = np.hypot(dx_g, dz_g) + 1e-6
        self._sdf_gx = (dx_g / norm).astype(np.float32)
        self._sdf_gz = (dz_g / norm).astype(np.float32)

    @property
    def origin_world(self) -> tuple[float, float]:
        return self._origin_ix * self.grid_res_m, self._origin_iz * self.grid_res_m

    def is_static_cell(self, wx: float, wz: float, threshold: float = 0.52) -> bool:
        gx = int(math.floor(wx / self.grid_res_m)) - self._origin_ix
        gz = int(math.floor(wz / self.grid_res_m)) - self._origin_iz
        if 0 <= gx < self.grid_n and 0 <= gz < self.grid_n:
            # Check 3x3 neighborhood so slightly noisy wall hits are still classified as static
            x0, x1 = max(0, gx - 1), min(self.grid_n, gx + 2)
            z0, z1 = max(0, gz - 1), min(self.grid_n, gz + 2)
            return bool(np.max(self._occ_grid[z0:z1, x0:x1]) >= threshold)
        return False

    def _ray_clear_in_sdf(self, x0: float, z0: float, dx: float, dz: float, max_dist: float, min_clear: float = 0.25) -> float:
        ox, oz = self.origin_world
        step = self.grid_res_m
        d = step
        while d <= max_dist:
            wx = x0 + dx * d
            wz = z0 + dz * d
            gx = int(math.floor((wx - ox) / self.grid_res_m))
            gz = int(math.floor((wz - oz) / self.grid_res_m))
            if not (0 <= gx < self.grid_n and 0 <= gz < self.grid_n):
                return d
            if self._sdf_grid[gz, gx] < min_clear:
                return max(0.0, d - min_clear)
            d += step
        return max_dist

    def record_taboo(self, wx: float, wz: float, sim_time: float, strength: float = 1.0) -> None:
        """Record a world-frame dead-end / oscillation trap anchor (pure physical pose, decays over 28s)."""
        self._taboo_anchors = [a for a in self._taboo_anchors if (sim_time - a[3]) <= 28.0]
        for a in self._taboo_anchors:
            if math.hypot(a[0] - wx, a[1] - wz) < 0.95:
                a[0] = 0.7 * a[0] + 0.3 * wx
                a[1] = 0.7 * a[1] + 0.3 * wz
                a[2] = min(2.6, a[2] + 0.45 * strength)
                a[3] = sim_time
                return
        if len(self._taboo_anchors) >= 24:
            self._taboo_anchors.pop(0)
        self._taboo_anchors.append([float(wx), float(wz), float(min(2.6, strength)), float(sim_time)])

    def active_taboo_points(self, sim_time: float) -> list[tuple[float, float, float]]:
        """Return currently active decaying taboo anchors [(wx, wz, eff_strength), ...]."""
        self._taboo_anchors = [a for a in self._taboo_anchors if (sim_time - a[3]) <= 28.0]
        out: list[tuple[float, float, float]] = []
        for wx, wz, st, t0 in self._taboo_anchors:
            age = max(0.0, sim_time - t0)
            eff = st * max(0.0, 1.0 - age / 28.0)
            if eff > 0.12:
                out.append((wx, wz, eff))
        return out

    def _scan_long_horizon_gaps(
        self,
        ego: EgoState,
        obs: RawSensorBundle,
        desired_left_rad: float,
        veh_lane_side: float = 0.0,
    ) -> tuple[float, float, float, float, float, float, float]:
        """Vectorized 6-14m 2D LiDAR navigable corridor & multi-gap funnel scanner (<0.25ms).

        Returns:
          (long_left_m, long_center_m, long_right_m,
           best_gap_left_rad, best_gap_width_m, best_gap_depth_m, ahead_deadend_risk)
        Convention: angle > 0 is LEFT, angle < 0 is RIGHT (matching lateral_bias & rel_left).
        """
        if not obs.lidar_valid or len(obs.lidar_ranges) == 0:
            return 9.0, 9.0, 9.0, float(np.clip(desired_left_rad, -0.8, 0.8)), 3.0, 9.0, 0.0

        ranges = obs.lidar_ranges
        n = len(ranges)
        # Convert raw LiDAR angles (-LEFT, +RIGHT) to left_angles (+LEFT, -RIGHT)
        left_angles = -(obs.lidar_angle_min + np.arange(n, dtype=np.float32) * obs.lidar_angle_step)
        n_bins = 40
        max_ang = math.radians(100.0)
        bin_step = (2.0 * max_ang) / n_bins
        bin_centers = -max_ang + (np.arange(n_bins, dtype=np.float32) + 0.5) * bin_step

        valid = np.isfinite(ranges) & (ranges > 0.14) & (np.abs(left_angles) < max_ang)
        raw_depth = np.full(n_bins, 14.0, dtype=np.float32)
        if np.any(valid):
            la_v = left_angles[valid]
            r_v = np.minimum(ranges[valid], 14.0)
            b_idx = np.clip(((la_v + max_ang) / bin_step).astype(np.int32), 0, n_bins - 1)
            # Fast minimum depth per 5-deg bin
            np.minimum.at(raw_depth, b_idx, r_v)

        # Eroded depth: 3-bin neighborhood minimum (~15 deg ~ 1.05m @ 4m) rejects narrow cracks!
        padded = np.pad(raw_depth, 1, mode="edge")
        eroded = np.minimum(np.minimum(padded[:-2], padded[1:-1]), padded[2:])

        # Sector depths (LEFT: +18..+68 deg, CENTER: -16..+16 deg, RIGHT: -68..-18 deg)
        deg = np.degrees(bin_centers)
        l_mask = (deg >= 18.0) & (deg <= 68.0)
        c_mask = (deg >= -16.0) & (deg <= 16.0)
        r_mask = (deg >= -68.0) & (deg <= -18.0)
        long_left = float(np.max(eroded[l_mask])) if np.any(l_mask) else 9.0
        long_center = float(np.percentile(eroded[c_mask], 25)) if np.any(c_mask) else 9.0
        long_right = float(np.max(eroded[r_mask])) if np.any(r_mask) else 9.0

        # Identify best contiguous navigable gap (prefer deep, wide, goal-aligned openings away from vehicle lane!)
        desired_clamped = float(np.clip(desired_left_rad, -math.radians(82.0), math.radians(82.0)))
        best_score = -1e9
        best_ang = desired_clamped
        best_w = 1.2
        best_d = long_center

        # Scan candidate gap thresholds (3.6m deep corridors first, fallback to 2.1m tight corridors)
        found_gap = False
        for thresh in (3.6, 2.1, 1.3):
            open_bins = eroded >= thresh
            if not np.any(open_bins):
                continue
            i = 0
            while i < n_bins:
                if not open_bins[i]:
                    i += 1
                    continue
                j = i
                while j < n_bins and open_bins[j]:
                    j += 1
                # Contiguous open sector [i, j)
                span_rad = (j - i) * bin_step
                seg_depths = eroded[i:j]
                seg_angs = bin_centers[i:j]
                eff_d = float(np.percentile(seg_depths, 65))
                width_m = 2.0 * min(eff_d, 6.0) * math.sin(min(span_rad * 0.5, 1.2))
                min_pass_w = 2.0 * ego.robot_radius + 0.30
                if width_m >= min_pass_w or thresh <= 1.35:
                    # Pick aim angle inside this gap closest to desired_clamped while staying >= 1 bin off walls!
                    inner_lo = i + (1 if (j - i) >= 3 else 0)
                    inner_hi = j - (1 if (j - i) >= 3 else 0)
                    cand_angs = bin_centers[inner_lo:inner_hi]
                    idx_near = int(np.argmin(np.abs(cand_angs - desired_clamped)))
                    aim_ang = float(cand_angs[idx_near])
                    aim_depth = float(eroded[inner_lo + idx_near])
                    align = math.cos(aim_ang - desired_clamped)
                    veh_pen = 0.0
                    if veh_lane_side > 0.5 and aim_ang > 0.18:
                        veh_pen = 2.6
                    elif veh_lane_side < -0.5 and aim_ang < -0.18:
                        veh_pen = 2.6
                    score = (
                        min(aim_depth, 11.0) * (0.42 + 0.58 * max(-0.2, align))
                        + 0.45 * min(width_m, 4.5)
                        - 0.85 * abs(aim_ang - desired_clamped)
                        - veh_pen
                    )
                    if score > best_score:
                        best_score = score
                        best_ang = aim_ang
                        best_w = width_m
                        best_d = aim_depth
                        found_gap = True
                i = j
            if found_gap:
                break

        best_side = max(long_left, long_right)
        deadend_risk = 0.0
        if long_center < 4.2 and best_side > long_center + 1.1:
            deadend_risk = float(np.clip((4.2 - long_center) / 3.0, 0.0, 1.0))
        elif long_center < 2.2:
            deadend_risk = float(np.clip((2.4 - long_center) / 1.8, 0.0, 1.0))

        return long_left, long_center, long_right, best_ang, best_w, best_d, deadend_risk

    def record_vehicle_observations(self, sim_time: float, agents: list[TrackedAgent]) -> None:
        """Pure-sensor rolling memory of moving motor-vehicle positions & headings."""
        for ag in agents:
            if ag.agent_type == "VEH" and ag.speed > 1.40 and ag.dist_m < 18.0:
                self._veh_pts.append((float(ag.x), float(ag.z), float(ag.vx), float(ag.vz), float(sim_time)))
        # Prune stale observations (> 24s old)
        while self._veh_pts and (sim_time - self._veh_pts[0][4]) > 24.0:
            self._veh_pts.popleft()

    def query_vehicle_lane(self, ego: EgoState, road: RoadGeometry) -> tuple[float, int]:
        """Returns (veh_lane_ahead_m, veh_lane_side: +1 left, -1 right, 0 none — strictly PARALLEL lanes!)."""
        if not self._veh_pts:
            return 99.0, 0
        min_ahead = 99.0
        left_votes = 0
        right_votes = 0
        tx, tz = road.tangent_x, road.tangent_z
        lnx, lnz = road.left_nx, road.left_nz
        for vx, vz, vvx, vvz, _ in self._veh_pts:
            dx = vx - ego.x
            dz = vz - ego.z
            along = dx * tx + dz * tz
            lat = dx * lnx + dz * lnz
            if -2.5 <= along <= 10.5 and abs(lat) <= 7.0:
                if along >= 0.0 and abs(lat) <= 1.85:
                    min_ahead = min(min_ahead, along)
                # Only vote for parallel motor-vehicle lane side (reject perpendicular intersection traffic!)
                v_par = abs(vvx * tx + vvz * tz)
                v_perp = abs(vvx * lnx + vvz * lnz)
                if v_par > v_perp * 1.6 and v_par > 1.2:
                    if lat > 0.85:
                        left_votes += 1
                    elif lat < -0.85:
                        right_votes += 1
        side = 0
        if left_votes >= 3 and left_votes >= right_votes + 3:
            side = 1
        elif right_votes >= 3 and right_votes >= left_votes + 3:
            side = -1
        return min_ahead, side

    def _facade_wall_dist(self, x0: float, z0: float, tx: float, tz: float, nx: float, nz: float) -> float:
        """3-point along-tangent median wall distance (rejects single poles/doorways/peds)."""
        samples = [
            self._ray_clear_in_sdf(x0 + tx * ds, z0 + tz * ds, nx, nz, max_dist=10.5, min_clear=0.18)
            for ds in (-0.75, 0.0, 0.75)
        ]
        samples.sort()
        return float(samples[1])

    def _detect_occlusion_edge(self, ego: EgoState, obs: RawSensorBundle) -> tuple[bool, float]:
        """Detect sharp LiDAR range discontinuities (blind corners / parked vans)."""
        if not obs.lidar_valid or len(obs.lidar_ranges) < 10:
            return False, 99.0
        ranges = obs.lidar_ranges
        angles = obs.lidar_angle_min + np.arange(len(ranges), dtype=np.float32) * obs.lidar_angle_step
        front = np.abs(angles) < math.radians(52.0)
        idx = np.nonzero(front)[0]
        if len(idx) < 4:
            return False, 99.0
        r = ranges[idx]
        dr = np.abs(np.diff(r))
        near = np.minimum(r[:-1], r[1:])
        edges = (dr > 2.2) & (near > 0.8) & (near < 5.5)
        if np.any(edges):
            return True, float(np.min(near[edges]))
        return False, 99.0

    @staticmethod
    def _corner_exit(ego: EgoState, samples: np.ndarray, idx: int, candidates: np.ndarray) -> int:
        """Resolve an ambiguous projection onto the two legs of a right turn."""
        forward = np.array([math.sin(ego.yaw), -math.cos(ego.yaw)])
        if abs(float(samples[idx, 2:4] @ forward)) > .45:
            return idx
        along = samples[candidates, 6] - samples[idx, 6]
        nearby = candidates[(along > .5) & (along < 3.5)]
        if not len(nearby):
            return idx
        tangent = samples[nearby, 2:4]
        delta = samples[nearby, :2] - [ego.x, ego.z]
        # A point ahead along the exit would cut a corner. Require the
        # robot to have reached the new leg, with its projection in range.
        offset = np.sum(tangent * delta, axis=1)
        aligned = ((tangent @ forward > .96) & (np.abs(offset) < .17)
                   & (np.sum(delta ** 2, axis=1) < 1.85 ** 2))
        if not aligned.any():
            return idx
        return int(nearby[aligned][np.argmin(np.abs(offset[aligned]))])

    def update(self, ego: EgoState, obs: RawSensorBundle) -> tuple[RoadGeometry, NavGoal, np.ndarray]:
        route = obs.route
        corridor = None
        if self.prefer_public_landmark_route and obs.guidance_level == "coarse" and len(obs.macro_waypoints) >= 2:
            # Published landmarks anchor the coarse map ribbon to the sidewalk.
            corridor = obs.route
            route = obs.macro_waypoints
        sparse = (obs.guidance_level in ("waypoint-only", "coarse") and len(route) >= 2
                  and not obs.online_astar_active and not obs.scene_is_indoor)
        if sparse:
            key = (route.tobytes(), corridor.tobytes() if corridor is not None else b"")
            if self._sparse_key != key:
                self._sparse_key = key
                self._street_route = _street_corners(route, ego.yaw, corridor)
            route = self._street_route
        manifold = self._ensure_manifold(route, obs.checkpoints)
        self._update_sdf(ego, obs)

        # Restrict projection search window to active checkpoint leg so looping/crossing routes never jump
        s_col = manifold[:, 6]
        total_len = float(s_col[-1])
        leg_lo = 0.0
        leg_hi = total_len
        if len(self._cp_s) > 0:
            if obs.next_checkpoint > 0 and obs.next_checkpoint - 1 < len(self._cp_s):
                leg_lo = max(0.0, self._cp_s[obs.next_checkpoint - 1] - 4.0)
            if obs.next_checkpoint < len(self._cp_s):
                leg_hi = min(total_len, self._cp_s[obs.next_checkpoint] + 4.0)

        # Monotone local window around last progress (prevents jumping across self-crossing routes)
        prev_s = float(s_col[self._last_s_idx]) if self._last_s_idx < len(s_col) else leg_lo
        win_lo = max(leg_lo, prev_s - 3.0)
        win_hi = min(leg_hi, prev_s + 10.0)
        if sparse and obs.sim_time < self._exit_until:
            win_lo = max(win_lo, min(self._exit_floor, win_hi))
        leg_mask = (s_col >= win_lo) & (s_col <= win_hi)
        cand_idx = np.nonzero(leg_mask)[0]
        if len(cand_idx) == 0:
            leg_mask = (s_col >= leg_lo) & (s_col <= leg_hi)
            cand_idx = np.nonzero(leg_mask)[0]
        if len(cand_idx) == 0:
            cand_idx = np.arange(len(manifold))

        dx = ego.x - manifold[cand_idx, 0]
        dz = ego.z - manifold[cand_idx, 1]
        d2 = dx * dx + dz * dz
        best_local = int(np.argmin(d2))
        best_idx = int(cand_idx[best_local])
        # Fallback global leg search if somehow far from local window (> 4m)
        if float(d2[best_local]) > 16.0:
            full_mask = (s_col >= leg_lo) & (s_col <= leg_hi)
            full_idx = np.nonzero(full_mask)[0]
            if len(full_idx) > 0:
                fdx = ego.x - manifold[full_idx, 0]
                fdz = ego.z - manifold[full_idx, 1]
                best_idx = int(full_idx[int(np.argmin(fdx * fdx + fdz * fdz))])
        # At a wide corner a robot on the outgoing sidewalk can still be
        # closer to the incoming segment. Use heading to break this tie
        # only after a standstill. Keep the original checkpoint window.
        if (sparse and ego.stuck_duration_s >= 3. and ego.net_progress_4s_m < .15
                and abs(ego.speed) < .08 and obs.sim_time >= self._exit_until):
            exit_idx = self._corner_exit(ego, manifold, best_idx, cand_idx)
            if exit_idx != best_idx:
                best_idx = exit_idx
                self._exit_floor = float(s_col[best_idx]) - .12
                self._exit_until = obs.sim_time + 4.
        self._last_s_idx = best_idx

        sp = manifold[best_idx]
        sx, sz, tx, tz, lnx, lnz, s_now, kappa_ego = [float(v) for v in sp]
        signed_d = (ego.x - sx) * lnx + (ego.z - sz) * lnz
        tangent_yaw = math.atan2(tx, -tz)
        heading_err = wrap_angle(tangent_yaw - ego.yaw)

        # Lookahead curvature & upcoming turn within 12m
        look_mask = (s_col >= s_now) & (s_col <= s_now + 10.0)
        max_kappa = float(np.max(manifold[look_mask, 7])) if np.any(look_mask) else kappa_ego

        next_turn_dist = 99.0
        next_turn_angle = 0.0
        ahead_idx = np.nonzero((s_col > s_now + 0.5) & (s_col <= s_now + 14.0))[0]
        for j in ahead_idx:
            t_yaw = math.atan2(float(manifold[j, 2]), float(-manifold[j, 3]))
            ang = wrap_angle(t_yaw - tangent_yaw)
            if abs(ang) > 0.35:
                next_turn_dist = float(s_col[j] - s_now)
                next_turn_angle = ang
                break

        # Physical LiDAR-based corridor clearances (use body half-width for front ray so parallel side walls
        # at 0.33m don't falsely report front_clear=0.0m, and report true wall distance for left/right!)
        left_clear = self._ray_clear_in_sdf(ego.x, ego.z, lnx, lnz, max_dist=6.0, min_clear=0.16)
        right_clear = self._ray_clear_in_sdf(ego.x, ego.z, -lnx, -lnz, max_dist=6.0, min_clear=0.16)
        front_clear = self._ray_clear_in_sdf(
            ego.x, ego.z, tx, tz, max_dist=9.0, min_clear=min(ego.robot_radius * 0.56, 0.26)
        )
        # 3-point continuous building-facade probe (up to 10.5m) + front-left/front-right slalom cones
        left_wall_dist = self._facade_wall_dist(ego.x, ego.z, tx, tz, lnx, lnz)
        right_wall_dist = self._facade_wall_dist(ego.x, ego.z, tx, tz, -lnx, -lnz)
        c28, s28 = 0.8829, 0.4695
        fl_clear = self._ray_clear_in_sdf(
            ego.x, ego.z, tx * c28 + lnx * s28, tz * c28 + lnz * s28,
            max_dist=6.0, min_clear=min(ego.robot_radius * 0.56, 0.26),
        )
        fr_clear = self._ray_clear_in_sdf(
            ego.x, ego.z, tx * c28 - lnx * s28, tz * c28 - lnz * s28,
            max_dist=6.0, min_clear=min(ego.robot_radius * 0.56, 0.26),
        )
        corridor_w = min(8.0, left_clear + right_clear + 0.32)

        occ_edge, occ_dist = self._detect_occlusion_edge(ego, obs)

        # Track active raw route segment vertex AND legal macro corner waypoints (Track A / B)
        eval_track = str(getattr(obs, "eval_track", "track-c") or "track-c")
        mission_cw = max(1.8, float(getattr(obs, "corridor_width_m", 1.8) or 1.8))
        guidance_lvl = str(getattr(obs, "guidance_level", "precise") or "precise")
        reach_r = 0.32 if eval_track == "track-c" else min(2.6, mission_cw * 0.34)
        pass_r = 1.80 if eval_track == "track-c" else min(7.5, mission_cw * 0.85)
        seg_end_x = float(route[-1, 0])
        seg_end_z = float(route[-1, 1])
        seg_rem = 99.0
        if len(self._raw_route) >= 2:
            while self._active_wp_idx < len(self._raw_route) - 1:
                wx_p = float(self._raw_route[self._active_wp_idx - 1, 0])
                wz_p = float(self._raw_route[self._active_wp_idx - 1, 1])
                wx_t = float(self._raw_route[self._active_wp_idx, 0])
                wz_t = float(self._raw_route[self._active_wp_idx, 1])
                dist_wp = math.hypot(wx_t - ego.x, wz_t - ego.z)
                seg_dx = wx_t - wx_p
                seg_dz = wz_t - wz_p
                seg_l = math.hypot(seg_dx, seg_dz) + 1e-6
                past_along = ((ego.x - wx_t) * seg_dx + (ego.z - wz_t) * seg_dz) / seg_l
                if dist_wp < reach_r or (past_along > 0.12 and dist_wp < pass_r):
                    self._active_wp_idx += 1
                else:
                    break
            seg_end_x = float(self._raw_route[self._active_wp_idx, 0])
            seg_end_z = float(self._raw_route[self._active_wp_idx, 1])
            seg_rem = math.hypot(seg_end_x - ego.x, seg_end_z - ego.z)

        # Track legal macro corner waypoints (used by Track A/B fair Point-Goal & CoaP U-corridor!)
        obs_macro = route if sparse else getattr(obs, "macro_waypoints", None)
        if obs_macro is None or len(obs_macro) < 2:
            obs_macro = route
        obs_macro = np.asarray(obs_macro, dtype=np.float32).reshape(-1, 2)
        if len(self._macro_wps) != len(obs_macro) or (
            len(obs_macro) > 0 and float(np.max(np.abs(self._macro_wps - obs_macro))) > 0.05
        ):
            self._macro_wps = obs_macro.copy()
            self._macro_wp_idx = min(1, max(0, len(self._macro_wps) - 1))
        macro_x, macro_z = float(self._macro_wps[-1, 0]), float(self._macro_wps[-1, 1])
        macro_dist = math.hypot(macro_x - ego.x, macro_z - ego.z)
        if len(self._macro_wps) >= 2:
            m_reach = 0.35 if eval_track == "track-c" else 2.8
            m_pass = 1.80 if eval_track == "track-c" else 5.5
            while self._macro_wp_idx < len(self._macro_wps) - 1:
                mp_x = float(self._macro_wps[self._macro_wp_idx - 1, 0])
                mp_z = float(self._macro_wps[self._macro_wp_idx - 1, 1])
                mt_x = float(self._macro_wps[self._macro_wp_idx, 0])
                mt_z = float(self._macro_wps[self._macro_wp_idx, 1])
                md = math.hypot(mt_x - ego.x, mt_z - ego.z)
                mdx, mdz = mt_x - mp_x, mt_z - mp_z
                ml = math.hypot(mdx, mdz) + 1e-6
                mpast = ((ego.x - mt_x) * mdx + (ego.z - mt_z) * mdz) / ml
                if md < m_reach or (mpast > 0.20 and md < m_pass):
                    self._macro_wp_idx += 1
                else:
                    break
            macro_x = float(self._macro_wps[self._macro_wp_idx, 0])
            macro_z = float(self._macro_wps[self._macro_wp_idx, 1])
            macro_dist = math.hypot(macro_x - ego.x, macro_z - ego.z)

        # Long-horizon 6-14m LiDAR navigable corridor & multi-gap foresight
        if eval_track == "track-a" and len(self._macro_wps) >= 2:
            des_yaw = heading_xz(np.array([ego.x, ego.z]), np.array([macro_x, macro_z]))
        else:
            des_yaw = tangent_yaw
        # Convert CityNav yaw error (+RIGHT, -LEFT) to left-positive bearing (+LEFT, -RIGHT)
        desired_left_rad = -wrap_angle(des_yaw - ego.yaw)
        (
            long_left,
            long_center,
            long_right,
            best_gap_left_rad,
            best_gap_width_m,
            best_gap_depth_m,
            ahead_deadend_risk,
        ) = self._scan_long_horizon_gaps(ego, obs, desired_left_rad)

        road = RoadGeometry(
            s=s_now,
            total_length=total_len,
            center_offset_m=signed_d,
            heading_err_rad=heading_err,
            tangent_x=tx,
            tangent_z=tz,
            left_nx=lnx,
            left_nz=lnz,
            curvature_ego=kappa_ego,
            max_curvature=max_kappa,
            next_turn_dist_m=next_turn_dist,
            next_turn_angle_rad=next_turn_angle,
            left_clear_m=left_clear,
            right_clear_m=right_clear,
            front_clear_m=front_clear,
            corridor_width_m=corridor_w,
            occlusion_edge_ahead=occ_edge,
            occlusion_dist_m=occ_dist,
            active_seg_end_x=seg_end_x,
            active_seg_end_z=seg_end_z,
            active_seg_rem_m=seg_rem,
            eval_track=eval_track,
            guidance_level=guidance_lvl,
            mission_corridor_width_m=mission_cw,
            macro_goal_x=macro_x,
            macro_goal_z=macro_z,
            macro_goal_dist_m=macro_dist,
            macro_wp_index=self._macro_wp_idx,
            macro_wp_count=len(self._macro_wps),
            left_wall_dist_m=left_wall_dist,
            right_wall_dist_m=right_wall_dist,
            front_left_clear_m=fl_clear,
            front_right_clear_m=fr_clear,
            long_clear_left_m=long_left,
            long_clear_center_m=long_center,
            long_clear_right_m=long_right,
            best_gap_left_rad=best_gap_left_rad,
            best_gap_width_m=best_gap_width_m,
            best_gap_depth_m=best_gap_depth_m,
            ahead_deadend_risk=ahead_deadend_risk,
        )

        # Navigation goal (next checkpoint if active, else final goal)
        cps_rem = max(0, len(obs.checkpoints) - obs.next_checkpoint)
        if cps_rem > 0:
            gx, gz = float(obs.checkpoints[obs.next_checkpoint, 0]), float(obs.checkpoints[obs.next_checkpoint, 1])
            mode = "CHECKPOINT"
        else:
            gx, gz = float(route[-1, 0]), float(route[-1, 1])
            mode = "POINT"
        dist_goal = math.hypot(gx - ego.x, gz - ego.z)
        remaining_m = max(0.0, total_len - s_now)
        if cps_rem == 0 and dist_goal < 4.0:
            mode = "APPROACH"
        bearing = wrap_angle(heading_xz(np.array([ego.x, ego.z]), np.array([gx, gz])) - ego.yaw)

        nav_goal = NavGoal(
            goal_x=gx,
            goal_z=gz,
            dist_m=dist_goal,
            bearing_rad=bearing,
            remaining_route_m=remaining_m,
            checkpoints_remaining=cps_rem,
            mode=mode,
        )
        return road, nav_goal, manifold
