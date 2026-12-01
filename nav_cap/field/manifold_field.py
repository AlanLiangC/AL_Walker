"""Manifold tangent guidance + route corridor recovery + real LiDAR EDT-SDF barrier."""
from __future__ import annotations

import math
import numpy as np

from nav_cap.types import FieldParams, WorldState


def project_point_to_manifold(
    px: float,
    pz: float,
    manifold: np.ndarray,
    s_hint: float | None = None,
) -> tuple[int, float, float, float, float, float, float, float, float]:
    """Project (px, pz) onto (S, 8) manifold [x, z, tx, tz, lnx, lnz, s, kappa].

    Returns (idx, sx, sz, tx, tz, lnx, lnz, s_val, signed_d).
    """
    if s_hint is not None and len(manifold) > 24:
        s_col = manifold[:, 6]
        mask = (s_col >= s_hint - 6.0) & (s_col <= s_hint + 14.0)
        cand = np.nonzero(mask)[0]
        if len(cand) > 0:
            dx = px - manifold[cand, 0]
            dz = pz - manifold[cand, 1]
            idx = int(cand[int(np.argmin(dx * dx + dz * dz))])
        else:
            dx = px - manifold[:, 0]
            dz = pz - manifold[:, 1]
            idx = int(np.argmin(dx * dx + dz * dz))
    else:
        dx = px - manifold[:, 0]
        dz = pz - manifold[:, 1]
        idx = int(np.argmin(dx * dx + dz * dz))

    sp = manifold[idx]
    sx, sz, tx, tz, lnx, lnz, s_val = (
        float(sp[0]),
        float(sp[1]),
        float(sp[2]),
        float(sp[3]),
        float(sp[4]),
        float(sp[5]),
        float(sp[6]),
    )
    signed_d = (px - sx) * lnx + (pz - sz) * lnz
    return idx, sx, sz, tx, tz, lnx, lnz, s_val, signed_d


def _sample_sdf_and_grad(px: float, pz: float, world: WorldState) -> tuple[float, float, float]:
    if world.sdf_grid is None or world.sdf_grad_x is None or world.sdf_grad_z is None:
        return 5.0, 0.0, 0.0
    g_n = world.sdf_grid.shape[0]
    gx = int(math.floor((px - world.sdf_origin_x) / world.sdf_res_m))
    gz = int(math.floor((pz - world.sdf_origin_z) / world.sdf_res_m))
    if 0 <= gx < g_n and 0 <= gz < g_n:
        return (
            float(world.sdf_grid[gz, gx]),
            float(world.sdf_grad_x[gz, gx]),
            float(world.sdf_grad_z[gz, gx]),
        )
    return 5.0, 0.0, 0.0


def eval_manifold_sdf_field(
    px: float,
    pz: float,
    world: WorldState,
    params: FieldParams,
    *,
    s_hint: float | None = None,
) -> tuple[float, float, float, float, float]:
    """Compute v_manifold(px, pz) in XZ.

    Returns (vx, vz, tx, tz, s_val).
    """
    manifold = world.manifold_samples
    if manifold is None or len(manifold) == 0:
        dx = world.goal.goal_x - px
        dz = world.goal.goal_z - pz
        d = math.hypot(dx, dz) + 1e-6
        spd = params.v_max * min(1.0, d / 1.8)
        return (dx / d) * spd, (dz / d) * spd, dx / d, dz / d, 0.0

    idx, _, _, tx, tz, lnx, lnz, s_val, signed_d = project_point_to_manifold(
        px, pz, manifold, s_hint=s_hint
    )
    kappa = float(manifold[idx, 7])
    total_s = float(manifold[-1, 6])

    # 1. Adaptive lookahead anchor along corner-safe spline (tighter on sharp turns!)
    base_look = max(0.85, 2.35 - kappa * 2.2) * params.lookahead_scale
    target_s = min(total_s, s_val + base_look)
    # Linear scan forward from idx (very short: ~3-8 samples)
    look_idx = idx
    n_s = len(manifold)
    while look_idx + 1 < n_s and float(manifold[look_idx, 6]) < target_s:
        look_idx += 1
    lsp = manifold[look_idx]

    # Clamp desired lateral bias inside BOTH physical corridor clearances AND sidewalk safety envelope
    max_lat = 0.72
    eff_bias = float(
        np.clip(
            params.lateral_bias,
            -min(max_lat, max(0.0, world.road.right_clear_m - world.ego.robot_radius * 0.55)),
            min(max_lat, max(0.0, world.road.left_clear_m - world.ego.robot_radius * 0.55)),
        )
    )
    anchor_x = float(lsp[0]) + float(lsp[4]) * eff_bias
    anchor_z = float(lsp[1]) + float(lsp[5]) * eff_bias
    dx_a = anchor_x - px
    dz_a = anchor_z - pz
    d_a = math.hypot(dx_a, dz_a) + 1e-6

    # Blend local tangent and lookahead anchor
    dir_x = 0.42 * tx + 0.58 * (dx_a / d_a)
    dir_z = 0.42 * tz + 0.58 * (dz_a / d_a)
    dir_norm = math.hypot(dir_x, dir_z) + 1e-6

    # Smooth terminal deceleration when approaching final goal (no checkpoints remaining)
    final_slow = 1.0
    if world.goal.checkpoints_remaining == 0:
        d_goal = math.hypot(world.goal.goal_x - px, world.goal.goal_z - pz)
        if d_goal < 2.2:
            final_slow = max(0.22, d_goal / 2.2)

    # Curvature speed attenuation
    curve_slow = max(0.42, 1.0 - max(0.0, kappa - 0.18) * 0.72)
    cruise_v = params.v_max * params.k_tangent * 0.80 * final_slow * curve_slow

    vx = (dir_x / dir_norm) * cruise_v
    vz = (dir_z / dir_norm) * cruise_v

    # 2. Lateral route-corridor restoring force (prevents drifting onto roadways -> jaywalk)
    d_err = eff_bias - signed_d
    # Strong quadratic-like restoring barrier when |signed_d| > 0.85m so robot stays on sidewalk!
    lane_gain = params.k_lane * (2.4 if abs(signed_d) > 0.85 else 1.05)
    vx += lnx * float(np.clip(d_err * lane_gain, -2.4, 2.4))
    vz += lnz * float(np.clip(d_err * lane_gain, -2.4, 2.4))

    # 3. Real LiDAR EDT-SDF static obstacle & curb barrier (+grad SDF points away from obstacles)
    sdf_d, gx, gz = _sample_sdf_and_grad(px, pz, world)
    safe_wall = world.ego.robot_radius + 0.58
    if sdf_d < safe_wall:
        pen = max(0.0, (safe_wall - sdf_d) / max(0.15, safe_wall - world.ego.robot_radius * 0.65))
        wall_mag = params.k_boundary * max(0.85, params.v_max) * 1.30 * (pen ** 1.6)
        wall_mag = min(wall_mag, 4.0)
        vx += gx * wall_mag
        vz += gz * wall_mag

    return vx, vz, tx, tz, s_val
