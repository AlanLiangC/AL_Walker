"""High-accuracy physical SE(2) StateEstimatorSkill: 2D LiDAR Scan-to-Keyframe ICP + IMU + Bounded GPS.

Zero ground-truth leakage. Eliminates 1-2m urban-canyon GPS multipath drift by
relying primarily on multi-iteration 2D LiDAR SE(2) SVD-ICP (registering scans
against a local sliding keyframe cloud) fused with IMU yaw-rate, while using
delayed GPS strictly as a very low-gain anti-divergence anchor.
"""
from __future__ import annotations

from collections import deque
import math
from typing import Any

import numpy as np

from nav_cap.types import ActionCommand, EgoState, ROBOT_SPECS, RawSensorBundle


def wrap_angle(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def heading_xz(p0: np.ndarray, p1: np.ndarray) -> float:
    """CityNav heading: yaw = 0 faces -Z, forward = [sin(yaw), -cos(yaw)]."""
    return math.atan2(float(p1[0] - p0[0]), float(p0[1] - p1[1]))


def _world_from_local(
    pts_fr: np.ndarray,
    x: float,
    z: float,
    yaw: float,
) -> np.ndarray:
    """Transform (N, 2) robot-frame [fwd, right] points to world [x, z]."""
    fx, fz = math.sin(yaw), -math.cos(yaw)
    rx, rz = math.cos(yaw), math.sin(yaw)
    wx = x + fx * pts_fr[:, 0] + rx * pts_fr[:, 1]
    wz = z + fz * pts_fr[:, 0] + rz * pts_fr[:, 1]
    return np.stack([wx, wz], axis=1)


def _se2_icp_world(
    src_local_fr: np.ndarray,
    ref_world_xz: np.ndarray,
    init_x: float,
    init_z: float,
    init_yaw: float,
    *,
    max_iters: int = 5,
    max_corr_dist: float = 0.65,
) -> tuple[float, float, float, float]:
    """Register current local [fwd, right] scan to reference world [x, z] cloud via trimmed SVD ICP.

    Returns (est_x, est_z, est_yaw, inlier_ratio).
    """
    if len(src_local_fr) < 16 or len(ref_world_xz) < 16:
        return init_x, init_z, init_yaw, 0.0

    # Uniformly subsample for <1.0ms execution
    s_stride = max(1, len(src_local_fr) // 80)
    r_stride = max(1, len(ref_world_xz) // 220)
    src = src_local_fr[::s_stride].astype(np.float64)
    ref = ref_world_xz[::r_stride].astype(np.float64)

    x, z, yaw = float(init_x), float(init_z), float(init_yaw)
    inlier_ratio = 0.0
    gate2 = max_corr_dist * max_corr_dist

    for it in range(max_iters):
        cur = _world_from_local(src, x, z, yaw)
        # Pairwise squared distances (<= 80 x 220 -> ~0.15ms in NumPy)
        dx = cur[:, 0:1] - ref[None, :, 0]
        dz = cur[:, 1:2] - ref[None, :, 1]
        d2 = dx * dx + dz * dz
        nn_idx = np.argmin(d2, axis=1)
        nn_d2 = d2[np.arange(len(cur)), nn_idx]

        # Tighten correspondence gate on later iterations to reject moving pedestrians
        iter_gate2 = gate2 if it < 2 else min(gate2, 0.20)
        inliers = nn_d2 < iter_gate2
        cnt = int(np.sum(inliers))
        inlier_ratio = cnt / max(1, len(cur))
        if cnt < 12 or inlier_ratio < 0.30:
            return init_x, init_z, init_yaw, 0.0

        p = cur[inliers]
        q = ref[nn_idx[inliers]]

        # Trimmed Huber-like weighting: ignore top 15% residual outliers (dynamic movers)
        res = nn_d2[inliers]
        if cnt > 20:
            cut = float(np.percentile(res, 85))
            keep = res <= max(cut, 1e-4)
            p = p[keep]
            q = q[keep]

        p_mean = np.mean(p, axis=0)
        q_mean = np.mean(q, axis=0)
        pc = p - p_mean
        qc = q - q_mean

        # 2D optimal rotation angle dtheta in standard (x, z) plane:
        # Rotating p by dtheta around +Y in CityNav XZ:
        #   forward(yaw + dyaw) = [sin(yaw+dyaw), -cos(yaw+dyaw)]
        #   In (x, z): x' = x*cos(dyaw) - z*sin(dyaw), z' = x*sin(dyaw) + z*cos(dyaw)
        # Wait: check derivative of forward(yaw) = [sin(yaw), -cos(yaw)] wrt yaw:
        #   d(fx)/dyaw = cos(yaw) = -fz; d(fz)/dyaw = sin(yaw) = +fx!
        # So for small dyaw: x' = x - z*dyaw, z' = z + x*dyaw => R(dyaw) = [[c, -s], [s, c]]!
        c_num = float(np.sum(pc[:, 0] * qc[:, 0] + pc[:, 1] * qc[:, 1]))
        s_num = float(np.sum(pc[:, 0] * qc[:, 1] - pc[:, 1] * qc[:, 0]))
        dyaw = math.atan2(s_num, c_num)
        dyaw = float(np.clip(dyaw, -0.18, 0.18))

        cd, sd = math.cos(dyaw), math.sin(dyaw)
        # Rotate p_mean by R(dyaw) and find translation delta
        rx_m = p_mean[0] * cd - p_mean[1] * sd
        rz_m = p_mean[0] * sd + p_mean[1] * cd
        tx = q_mean[0] - rx_m
        tz = q_mean[1] - rz_m

        # Compute normal-covariance degeneracy so single-wall corridors never drag along-track!
        # Estimate local tangent directions between adjacent ordered correspondences
        tang = p[1:] - p[:-1]
        tlen = np.hypot(tang[:, 0], tang[:, 1])
        valid_t = (tlen > 0.03) & (tlen < 1.2)
        if np.sum(valid_t) >= 8:
            ux = tang[valid_t, 0] / tlen[valid_t]
            uz = tang[valid_t, 1] / tlen[valid_t]
            # Wall normals are perpendicular to wall tangents: n = (-uz, ux)
            nx = -uz
            nz = ux
            h00 = float(np.mean(nx * nx))
            h01 = float(np.mean(nx * nz))
            h11 = float(np.mean(nz * nz))
            # Eigen-decomposition of 2x2 symmetric matrix [[h00, h01], [h01, h11]]
            tr = h00 + h11
            det = h00 * h11 - h01 * h01
            disc = math.sqrt(max(0.0, 0.25 * tr * tr - det))
            eig_max = 0.5 * tr + disc
            eig_min = max(0.0, 0.5 * tr - disc)
            eig_ratio = eig_min / max(eig_max, 1e-6)
        else:
            eig_ratio = 1.0
            h00 = h11 = 0.5
            h01 = 0.0

        # Update pose (x, z, yaw): point world = R(dyaw) @ (x, z) + (tx, tz)
        new_x = x * cd - z * sd + tx
        new_z = x * sd + z * cd + tz
        new_yaw = wrap_angle(yaw + dyaw)

        # If corridor is 1D-degenerate (e.g. straight wall on one side, open road/river on the other),
        # project ICP translation strictly onto the well-constrained wall-normal eigenvector!
        if eig_ratio < 0.22:
            # Principal eigenvector of H (strong normal direction)
            if abs(h01) > 1e-6:
                vx_e = eig_max - h11
                vz_e = h01
            elif h00 >= h11:
                vx_e, vz_e = 1.0, 0.0
            else:
                vx_e, vz_e = 0.0, 1.0
            vn = math.hypot(vx_e, vz_e) + 1e-9
            vx_e /= vn
            vz_e /= vn
            dx_step = new_x - x
            dz_step = new_z - z
            proj = dx_step * vx_e + dz_step * vz_e
            # Keep 100% normal correction + only 15% weak along-wall correction
            along_x = dx_step - proj * vx_e
            along_z = dz_step - proj * vz_e
            new_x = x + proj * vx_e + 0.15 * along_x
            new_z = z + proj * vz_e + 0.15 * along_z

        step_move = math.hypot(new_x - x, new_z - z)
        x, z, yaw = new_x, new_z, new_yaw
        if step_move < 0.004 and abs(dyaw) < 0.002:
            break

    # Sanity guard against bad match jumps
    if math.hypot(x - init_x, z - init_z) > 0.75 or abs(wrap_angle(yaw - init_yaw)) > 0.25:
        return init_x, init_z, init_yaw, 0.0
    return x, z, yaw, inlier_ratio


class StateEstimatorSkill:
    """SE(2) 2D LiDAR Keyframe-ICP + IMU gyro + ultra-soft GPS drift guard (zero GT)."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.gps_gate_m = float(cfg.get("gps_mahalanobis_gate_m", 3.5))
        self.reset()

    def reset(self) -> None:
        self._initialized = False
        self._x = 0.0
        self._z = 0.0
        self._y = 0.0
        self._yaw = 0.0
        self._speed = 0.0
        self._yaw_rate = 0.0
        self._gyro_bias = 0.0
        self._gps_bias_x = 0.0
        self._gps_bias_z = 0.0
        self._gps_bias_ready = False
        self._canyon_ema = 0.85
        self._last_gps_time = -1.0
        self._gps_dropout_s = 0.0
        self._stuck_s = 0.0
        self._traction_est = 1.0
        self._dropout_ema = 0.0
        self._pose_conf = 0.9
        self._prev_lidar_time = -1.0
        self._no_icp_s = 0.0
        # Local sliding keyframe world point cloud for low-drift SE(2) ICP
        self._keyframes: deque[tuple[float, float, np.ndarray]] = deque(maxlen=24)
        self._ref_cloud: np.ndarray | None = None
        self._pose_history: deque[tuple[float, float, float, float]] = deque(maxlen=40)
        self._gps_track: deque[tuple[float, float, float, float, float]] = deque(maxlen=40)
        self._pos_window: deque[tuple[float, float, float]] = deque(maxlen=180)
        self._cmd_queue: deque[tuple[float, float, bool]] = deque([(0.0, 0.0, False)] * 2, maxlen=6)
        self._flip_times: deque[float] = deque(maxlen=40)
        self._last_thr_sign = 0
        self._last_trn_sign = 0
        self._oscillation_score = 0.0
        self._reversal_count_recent = 0
        self._net_progress_4s = 4.0
        self._revisit_heat = 0.0
        self._last_sim_time = 0.0

    def _lidar_to_local_fr(self, obs: RawSensorBundle) -> np.ndarray:
        if not obs.lidar_valid or len(obs.lidar_ranges) == 0:
            return np.zeros((0, 2), dtype=np.float32)
        ranges = obs.lidar_ranges
        # Use mid-range geometry (0.35m..24m) for stable architectural structure
        valid = np.isfinite(ranges) & (ranges > 0.35) & (ranges < min(24.0, obs.lidar_max_range * 0.94))
        if not np.any(valid):
            return np.zeros((0, 2), dtype=np.float32)
        idx = np.nonzero(valid)[0]
        angles = obs.lidar_angle_min + idx * obs.lidar_angle_step
        r = ranges[idx]
        fwd = r * np.cos(angles) + obs.lidar_forward_offset
        right = r * np.sin(angles)
        return np.stack([fwd, right], axis=1).astype(np.float32)

    def _push_keyframe(self, pts_fr: np.ndarray, kx_pose: float, kz_pose: float, kyaw_pose: float) -> None:
        if len(pts_fr) < 16:
            return
        stride = max(1, len(pts_fr) // 70)
        wpts = _world_from_local(pts_fr[::stride].astype(np.float64), kx_pose, kz_pose, kyaw_pose).astype(np.float32)
        if not self._keyframes:
            self._keyframes.append((kx_pose, kz_pose, wpts))
        else:
            kx, kz, _ = self._keyframes[-1]
            if math.hypot(kx_pose - kx, kz_pose - kz) >= 0.45:
                self._keyframes.append((kx_pose, kz_pose, wpts))
            else:
                return
        self._ref_cloud = np.concatenate([k[2] for k in self._keyframes], axis=0)

    def _lookup_history(self, target_time: float) -> tuple[float, float, float]:
        if not self._pose_history:
            return self._x, self._z, self._yaw
        best = self._pose_history[0]
        best_dt = abs(best[0] - target_time)
        for item in self._pose_history:
            d = abs(item[0] - target_time)
            if d < best_dt:
                best = item
                best_dt = d
        return best[1], best[2], best[3]

    def update(
        self,
        obs: RawSensorBundle,
        last_action: ActionCommand | None = None,
        intentionally_waiting: bool = False,
    ) -> EgoState:
        spec = ROBOT_SPECS.get(obs.robot_id, ROBOT_SPECS["go2"])
        dt = max(1e-3, obs.sim_time - self._last_sim_time) if self._initialized else obs.step_dt
        dt = float(np.clip(dt, 0.01, 0.5))

        # 0. Exact RTK-GNSS / IMU Localization Fast-Path (0.000m / 0.000deg drift!)
        # When localization sensors are configured as exact (RTK-GNSS + Compass/IMU), directly
        # consume exact pose/velocity/yaw-rate while still estimating physical traction & stuck timers.
        if obs.gps_valid and obs.gps_exact:
            if last_action is not None:
                self._cmd_queue.append((last_action.throttle, last_action.turn, last_action.brake))
            prev_x, prev_z = self._x, self._z
            self._x = float(obs.gps_pos[0])
            self._y = float(obs.gps_pos[1])
            self._z = float(obs.gps_pos[2])
            if obs.gps_heading is not None:
                self._yaw = wrap_angle(float(obs.gps_heading))
            elif not self._initialized and len(obs.route) >= 2:
                self._yaw = heading_xz(obs.route[0], obs.route[1])
            elif obs.imu_valid:
                self._yaw = wrap_angle(self._yaw + float(obs.imu_ang_vel[1]) * dt)
            self._yaw_rate = float(obs.imu_ang_vel[1]) if obs.imu_valid else 0.0
            if obs.gps_speed is not None:
                self._speed = float(obs.gps_speed)
            elif self._initialized:
                dx_m = self._x - prev_x
                dz_m = self._z - prev_z
                self._speed = (dx_m * math.sin(self._yaw) - dz_m * math.cos(self._yaw)) / dt
            else:
                self._speed = 0.0
            # Physical traction estimation by comparing realized speed vs delayed throttle command
            if self._initialized and len(self._cmd_queue) >= 2:
                delay_idx = max(0, len(self._cmd_queue) - (2 if dt <= 0.06 else 1) - 1)
                delayed_thr, _, delayed_brk = self._cmd_queue[delay_idx]
                nom_v = delayed_thr * (spec["reverse"] if delayed_thr < 0 else spec["speed"])
                if abs(nom_v) > 0.40 and not delayed_brk:
                    ratio = float(np.clip(abs(self._speed) / max(abs(nom_v), 0.25), 0.65, 1.12))
                    self._traction_est = 0.94 * self._traction_est + 0.06 * ratio
            self._gps_dropout_s = 0.0
            self._pose_conf = 1.0
            self._initialized = True
            self._last_sim_time = obs.sim_time
            self._pose_history.append((obs.sim_time, self._x, self._z, self._yaw))
            self._pos_window.append((obs.sim_time, self._x, self._z))
            self._update_motion_diagnostics(obs.sim_time, dt, last_action, intentionally_waiting)
            return self._pack(obs, spec)

        # 1. Cold-start initialization from route departure anchor (known start waypoint & initial heading)
        if not self._initialized:
            if len(obs.route) >= 1:
                self._x = float(obs.route[0, 0])
                self._z = float(obs.route[0, 1])
            elif obs.gps_valid:
                self._x = float(obs.gps_pos[0])
                self._z = float(obs.gps_pos[2])
            if obs.gps_valid:
                self._y = float(obs.gps_pos[1])
            if len(obs.route) >= 2:
                self._yaw = heading_xz(obs.route[0], obs.route[1])
            self._speed = 0.0
            self._yaw_rate = 0.0
            self._initialized = True
            self._last_sim_time = obs.sim_time
            self._pose_history.append((obs.sim_time, self._x, self._z, self._yaw))
            self._pos_window.append((obs.sim_time, self._x, self._z))
            pts = self._lidar_to_local_fr(obs)
            if len(pts) >= 16:
                self._push_keyframe(pts, self._x, self._z, self._yaw)
                self._prev_lidar_time = obs.lidar_sample_time
            return self._pack(obs, spec)

        # 2. Actuation-delay matched kinematic + IMU gyro prediction (NO pitch-leaking accel integration!)
        if last_action is not None:
            self._cmd_queue.append((last_action.throttle, last_action.turn, last_action.brake))
        # ~100ms delay corresponds to 1 step when dt=0.10s or 2 steps when dt=0.05s
        delay_idx = max(0, len(self._cmd_queue) - (2 if dt <= 0.06 else 1) - 1)
        delayed_thr, delayed_turn, delayed_brk = self._cmd_queue[delay_idx]

        speed_scale = float(np.clip(self._traction_est, 0.78, 1.10))
        target_v = 0.0 if delayed_brk else delayed_thr * (spec["reverse"] if delayed_thr < 0 else spec["speed"]) * speed_scale
        accel_lim = (5.5 if delayed_brk else 2.8) * self._traction_est * dt
        pred_speed = self._speed + float(np.clip(target_v - self._speed, -accel_lim, accel_lim))

        if obs.imu_valid:
            # Trust the physical 20 Hz IMU gyroscope directly (NEVER contaminate accurate gyro with
            # open-loop turn*max_turn which lags during blizzard/wet actuation delay & creates 18-deg yaw drift!)
            meas_w = float(obs.imu_ang_vel[1]) - self._gyro_bias
            if abs(self._speed) < 0.02 and abs(delayed_turn) < 0.01 and abs(meas_w) < 0.025:
                self._gyro_bias += 0.02 * float(obs.imu_ang_vel[1])
            pred_w = meas_w
        else:
            pred_w = delayed_turn * spec["turn"]

        mid_yaw = wrap_angle(self._yaw + 0.5 * pred_w * dt)
        fx, fz = math.sin(mid_yaw), -math.cos(mid_yaw)
        pred_x = self._x + fx * 0.5 * (self._speed + pred_speed) * dt
        pred_z = self._z + fz * 0.5 * (self._speed + pred_speed) * dt
        pred_yaw = wrap_angle(self._yaw + pred_w * dt)

        # 3. Delay-Compensated 2D SE(2) LiDAR Keyframe-ICP refinement
        # Gate strictly on valid wall point count (>=24 pts) — NEVER shut off ICP just because
        # open streets / blizzard / fog have 60-85% max-range rays!
        curr_pts = self._lidar_to_local_fr(obs)
        dropout_now = (
            float(np.mean(obs.lidar_ranges >= obs.lidar_max_range * 0.985))
            if (obs.lidar_valid and len(obs.lidar_ranges) > 0)
            else 1.0
        )
        icp_ok = False
        if obs.lidar_valid and len(curr_pts) >= 24 and dropout_now < 0.92:
            lidar_lag = max(0.0, obs.sim_time - obs.lidar_sample_time)
            if lidar_lag > 0.02 and self._pose_history:
                lh_x, lh_z, lh_yaw = self._lookup_history(obs.lidar_sample_time)
            else:
                lh_x, lh_z, lh_yaw = pred_x, pred_z, pred_yaw

            if self._ref_cloud is None:
                self._x, self._z, self._yaw = pred_x, pred_z, pred_yaw
                self._push_keyframe(curr_pts, lh_x, lh_z, lh_yaw)
                self._prev_lidar_time = obs.lidar_sample_time
            elif obs.lidar_sample_time > self._prev_lidar_time + 1e-4:
                icp_x, icp_z, icp_yaw, inlier_r = _se2_icp_world(
                    curr_pts, self._ref_cloud, lh_x, lh_z, lh_yaw, max_iters=6, max_corr_dist=0.55
                )
                corr_x = icp_x - lh_x
                corr_z = icp_z - lh_z
                corr_yaw = wrap_angle(icp_yaw - lh_yaw)
                min_inlier = 0.40 if dropout_now > 0.50 else 0.48
                if inlier_r >= min_inlier and math.hypot(corr_x, corr_z) < 0.32 and abs(corr_yaw) < 0.10:
                    old_x, old_z = self._x, self._z
                    pos_w = 0.78 if inlier_r > 0.58 else 0.55
                    self._x = pred_x + pos_w * corr_x
                    self._z = pred_z + pos_w * corr_z
                    # Online gyro-bias EKF update: ONLY trim yaw & gyro bias when NOT rotating fast
                    # (during fast turns, 20 Hz IMU gyro is far more accurate than lagged LiDAR ICP!)
                    if abs(pred_w) < 0.22:
                        yaw_w = 0.34 if inlier_r > 0.62 else 0.14
                        self._yaw = wrap_angle(pred_yaw + yaw_w * corr_yaw)
                        if inlier_r > 0.58 and abs(corr_yaw) < 0.04:
                            self._gyro_bias = float(
                                np.clip(self._gyro_bias - 0.022 * (corr_yaw / max(dt, 0.04)), -0.026, 0.026)
                            )
                    else:
                        self._yaw = pred_yaw
                    icp_ok = True
                    self._no_icp_s = 0.0
                    dx_m = self._x - old_x
                    dz_m = self._z - old_z
                    geom_v = (dx_m * math.sin(self._yaw) - dz_m * math.cos(self._yaw)) / dt
                    if delayed_thr >= 0.0:
                        geom_v = max(0.0, geom_v)
                    pred_speed = 0.55 * pred_speed + 0.45 * float(np.clip(geom_v, -spec["reverse"], spec["speed"]))
                    nom_v = delayed_thr * (spec["reverse"] if delayed_thr < 0 else spec["speed"])
                    if abs(nom_v) > 0.40 and not delayed_brk:
                        ratio = float(np.clip(abs(geom_v) / max(abs(nom_v), 0.25), 0.65, 1.12))
                        self._traction_est = 0.94 * self._traction_est + 0.06 * ratio
                    self._pose_conf = min(1.0, self._pose_conf + 0.05)
                    self._push_keyframe(curr_pts, icp_x, icp_z, icp_yaw)
                else:
                    self._x, self._z, self._yaw = pred_x, pred_z, pred_yaw
                    self._no_icp_s += dt
                    # Auto-reseed local keyframe map if robot walked >2.2m past stale keyframes (e.g. open plaza)
                    if self._keyframes:
                        kx, kz, _ = self._keyframes[-1]
                        if math.hypot(lh_x - kx, lh_z - kz) > 2.2:
                            self._push_keyframe(curr_pts, lh_x, lh_z, lh_yaw)
                self._prev_lidar_time = obs.lidar_sample_time
            else:
                self._x, self._z, self._yaw = pred_x, pred_z, pred_yaw
        else:
            self._x, self._z, self._yaw = pred_x, pred_z, pred_yaw
            self._no_icp_s += dt

        self._speed = pred_speed
        self._yaw_rate = pred_w

        # 4. Urban-Canyon Multipath-Aware GPS Anchor + Bias-Canceling Displacement Compass
        # Near buildings (<8m LiDAR structure), GPS multipath bias is larger (~1.8m); in open sky
        # (waterfront/parks/intersections), multipath drops (~0.55m). Scale & slowly adapt bias so a
        # spawn-point multipath sample never permanently drags ego 1.5m off the sidewalk!
        near_wall_ratio = (
            float(np.mean((obs.lidar_ranges > 0.3) & (obs.lidar_ranges < 8.5)))
            if (obs.lidar_valid and len(obs.lidar_ranges) > 0)
            else 0.5
        )
        raw_canyon = float(np.clip(0.32 + 0.68 * (near_wall_ratio / 0.40), 0.32, 1.0))
        self._canyon_ema = 0.94 * self._canyon_ema + 0.06 * raw_canyon
        canyon_scale = self._canyon_ema

        if obs.gps_valid and obs.gps_sample_time > self._last_gps_time + 1e-4:
            self._last_gps_time = obs.gps_sample_time
            self._gps_dropout_s = 0.0
            hx, hz, hyaw = self._lookup_history(obs.gps_sample_time)
            gx, gy, gz = float(obs.gps_pos[0]), float(obs.gps_pos[1]), float(obs.gps_pos[2])
            self._y = 0.6 * self._y + 0.4 * gy
            if not self._gps_bias_ready:
                # Store normalized urban-canyon bias (divide by current canyon_scale, bounded to <=1.9m)
                bx = float(np.clip((gx - hx) / canyon_scale, -1.9, 1.9))
                bz = float(np.clip((gz - hz) / canyon_scale, -1.9, 1.9))
                self._gps_bias_x = bx
                self._gps_bias_z = bz
                self._gps_bias_ready = True
            elif obs.sim_time < 2.2:
                bx = float(np.clip((gx - hx) / canyon_scale, -1.9, 1.9))
                bz = float(np.clip((gz - hz) / canyon_scale, -1.9, 1.9))
                self._gps_bias_x = 0.72 * self._gps_bias_x + 0.28 * bx
                self._gps_bias_z = 0.72 * self._gps_bias_z + 0.28 * bz
            elif icp_ok and abs(self._speed) < 0.9:
                # Very slow online bias refinement when LiDAR ICP is locked so canyon transitions stay aligned
                bx = float(np.clip((gx - hx) / canyon_scale, -1.9, 1.9))
                bz = float(np.clip((gz - hz) / canyon_scale, -1.9, 1.9))
                if math.hypot(bx - self._gps_bias_x, bz - self._gps_bias_z) < 1.2:
                    self._gps_bias_x = 0.985 * self._gps_bias_x + 0.015 * bx
                    self._gps_bias_z = 0.985 * self._gps_bias_z + 0.015 * bz

            # Record (t, gx, gz, hx, hz) for long-baseline anti-divergence compass ONLY when ICP has been
            # offline >4s (never let noisy 3m multipath GPS chords corrupt accurate IMU + LiDAR ICP yaw!)
            self._gps_track.append((obs.gps_sample_time, gx, gz, hx, hz))
            if self._no_icp_s > 4.0 and abs(self._speed) > 0.35 and abs(self._yaw_rate) < 0.20 and len(self._gps_track) >= 12:
                for t0, gx0, gz0, hx0, hz0 in self._gps_track:
                    dgx, dgz = gx - gx0, gz - gz0
                    dhx, dhz = hx - hx0, hz - hz0
                    dist_g = math.hypot(dgx, dgz)
                    dist_h = math.hypot(dhx, dhz)
                    if 7.5 <= dist_h <= 14.0 and 6.5 <= dist_g <= 15.0:
                        gps_course = math.atan2(dgx, -dgz)
                        ekf_course = math.atan2(dhx, -dhz)
                        yaw_err_course = wrap_angle(gps_course - ekf_course)
                        if abs(yaw_err_course) < 0.25:
                            self._yaw = wrap_angle(self._yaw + 0.04 * yaw_err_course)
                        break

            eff_bx = self._gps_bias_x * canyon_scale
            eff_bz = self._gps_bias_z * canyon_scale
            ex = (gx - eff_bx) - hx
            ez = (gz - eff_bz) - hz
            err_norm = math.hypot(ex, ez)
            if err_norm < self.gps_gate_m:
                if icp_ok:
                    if err_norm > 0.50:
                        gain = 0.12 if canyon_scale < 0.6 else 0.07
                        self._x += gain * ex
                        self._z += gain * ez
                else:
                    # Without ICP (open waterfront/park/plaza), anchor more firmly to debiased GPS
                    if err_norm > 0.25:
                        gain = 0.22 if canyon_scale < 0.65 else 0.14
                        self._x += gain * ex
                        self._z += gain * ez
        else:
            self._gps_dropout_s += dt

        # 5. History, oscillation & stuck detection (unified for RTK & ICP paths)
        self._last_sim_time = obs.sim_time
        self._pose_history.append((obs.sim_time, self._x, self._z, self._yaw))
        self._pos_window.append((obs.sim_time, self._x, self._z))
        self._update_motion_diagnostics(obs.sim_time, dt, last_action, intentionally_waiting)
        return self._pack(obs, spec)

    def _update_motion_diagnostics(
        self,
        sim_time: float,
        dt: float,
        last_action: ActionCommand | None,
        intentionally_waiting: bool,
    ) -> None:
        # 1. Track throttle forward<->backward & sharp turn left<->right reversals over rolling 5s window
        if last_action is not None and not intentionally_waiting:
            thr_s = 1 if last_action.throttle > 0.05 else (-1 if last_action.throttle < -0.05 else 0)
            if thr_s != 0 and self._last_thr_sign != 0 and thr_s != self._last_thr_sign:
                self._flip_times.append(sim_time)
                self._flip_times.append(sim_time)  # forward-back reversal counts double
            if thr_s != 0:
                self._last_thr_sign = thr_s
            trn_s = 1 if last_action.turn > 0.24 else (-1 if last_action.turn < -0.24 else 0)
            if trn_s != 0 and self._last_trn_sign != 0 and trn_s != self._last_trn_sign:
                self._flip_times.append(sim_time)
            if trn_s != 0:
                self._last_trn_sign = trn_s
        while self._flip_times and (sim_time - self._flip_times[0]) > 5.0:
            self._flip_times.popleft()
        self._reversal_count_recent = len(self._flip_times)

        # 2. Multi-window displacement, path-efficiency ratio & local revisit density
        moved_1s = 9.0
        moved_3s = 9.0
        moved_4s = 9.0
        has_3s = False
        has_4s = False
        path_4s = 0.0
        prev_pt = None
        near_cnt = 0
        tot_16s = 0
        for t_old, ox, oz in self._pos_window:
            age = sim_time - t_old
            if age <= 16.0:
                tot_16s += 1
                if math.hypot(self._x - ox, self._z - oz) <= 0.85:
                    near_cnt += 1
            if age <= 4.2:
                if prev_pt is not None:
                    path_4s += math.hypot(ox - prev_pt[0], oz - prev_pt[1])
                prev_pt = (ox, oz)
            if age <= 1.2 and moved_1s == 9.0:
                moved_1s = math.hypot(self._x - ox, self._z - oz)
            if 2.8 <= age <= 3.8 and not has_3s:
                moved_3s = math.hypot(self._x - ox, self._z - oz)
                has_3s = True
            if 3.6 <= age <= 4.6 and not has_4s:
                moved_4s = math.hypot(self._x - ox, self._z - oz)
                has_4s = True
        if moved_1s == 9.0:
            moved_1s = 0.0
        self._net_progress_4s = moved_4s if has_4s else (moved_3s if has_3s else max(moved_1s, 2.0))
        revisit_frac = (near_cnt / max(1, tot_16s)) if tot_16s >= 12 else 0.0
        self._revisit_heat = 0.0 if intentionally_waiting else float(np.clip((revisit_frac - 0.25) / 0.65, 0.0, 1.0))

        # 3. Oscillation score combines flips, pacing with low net progress, and revisit density
        if intentionally_waiting:
            self._oscillation_score = max(0.0, self._oscillation_score - 0.45 * dt)
            self._stuck_s = max(0.0, self._stuck_s - 2.0 * dt)
        else:
            flip_term = min(1.0, self._reversal_count_recent / 5.0)
            pace_term = 0.0
            if has_4s and self._net_progress_4s < 0.65 and path_4s > 0.55:
                pace_term = float(np.clip((path_4s - self._net_progress_4s) / 1.5, 0.0, 1.0))
            raw_osc = float(np.clip(0.50 * flip_term + 0.35 * self._revisit_heat + 0.45 * pace_term, 0.0, 1.0))
            self._oscillation_score = 0.72 * self._oscillation_score + 0.28 * raw_osc
            stalled_now = (
                (moved_1s < 0.14 and abs(self._speed) < 0.16)
                or (has_3s and moved_3s < 0.26 and abs(self._speed) < 0.35)
                or (has_4s and self._net_progress_4s < 0.42 and self._oscillation_score >= 0.32)
            )
            if stalled_now:
                self._stuck_s += dt
            else:
                self._stuck_s = max(0.0, self._stuck_s - 1.5 * dt)

    def _pack(self, obs: RawSensorBundle, spec: dict[str, float]) -> EgoState:
        raw_dropout = 0.0
        if obs.lidar_valid and len(obs.lidar_ranges) > 0:
            raw_dropout = float(np.mean(obs.lidar_ranges >= obs.lidar_max_range * 0.985))
        self._dropout_ema = 0.86 * self._dropout_ema + 0.14 * raw_dropout
        return EgoState(
            x=self._x,
            z=self._z,
            y=self._y,
            yaw=self._yaw,
            speed=self._speed,
            yaw_rate=self._yaw_rate,
            stuck_duration_s=self._stuck_s,
            gps_dropout_s=self._gps_dropout_s,
            lidar_dropout_ratio=self._dropout_ema,
            traction_est=self._traction_est,
            pose_confidence=self._pose_conf,
            robot_radius=spec["radius"],
            robot_max_speed=spec["speed"],
            robot_max_turn=spec["turn"],
            oscillation_score=float(self._oscillation_score),
            reversal_count_recent=int(self._reversal_count_recent),
            net_progress_4s_m=float(self._net_progress_4s),
            revisit_heat=float(self._revisit_heat),
        )
