"""Anisotropic dynamic obstacle repulsion + velocity-aware vortex + social group hull field."""
from __future__ import annotations

import math

from nav_cap.types import FieldParams, WorldState


def _closest_point_on_segment(
    px: float, pz: float, ax: float, az: float, bx: float, bz: float
) -> tuple[float, float]:
    dx = bx - ax
    dz = bz - az
    dd = dx * dx + dz * dz
    if dd < 1e-6:
        return ax, az
    t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / dd))
    return ax + t * dx, az + t * dz


def eval_social_vortex_field(
    px: float,
    pz: float,
    tx: float,
    tz: float,
    world: WorldState,
    params: FieldParams,
) -> tuple[float, float]:
    """Compute v_social(px, pz, t):
      1. Anisotropic personal-space repulsion (elongated in front of moving pedestrians).
      2. Velocity-aware tangential vortex deflection (passes BEHIND crossing pedestrians,
         towards wider LiDAR clearance side, and Keep-Right for oncoming encounters).
      3. Emergent SocialGroupHull capsule repulsion to prevent `group-cut` penalties.
    """
    vx_sum = 0.0
    vz_sum = 0.0
    r_ego = world.ego.robot_radius
    base_v = max(0.75, params.v_max)

    # Left normal of road tangent (tx, tz) in CityNav XZ
    lnx, lnz = tz, -tx

    # 1. Individual tracked dynamic agents
    for ag in world.agents:
        if ag.agent_type == "STATIC_TEMP":
            continue
        dx = px - ag.x
        dz = pz - ag.z
        dist = math.hypot(dx, dz)

        # Influence radius scales with agent class (larger for bikes/vehicles)
        type_mult = 1.45 if ag.agent_type == "VEH" else (1.25 if ag.agent_type == "BIKE" else 1.0)
        r_social = params.social_radius * type_mult
        influence_r = r_ego + ag.radius + r_social * 1.45

        if dist >= influence_r or dist < 1e-4:
            continue

        rx = dx / dist
        rz = dz / dist

        # Anisotropic elongation in front of pedestrian's heading (aligned with SocialMetrics)
        aniso_boost = 1.0
        if ag.agent_type == "PED" and ag.speed > 0.25:
            h_x = ag.vx / ag.speed
            h_z = ag.vz / ag.speed
            ahead_proj = dx * h_x + dz * h_z
            if ahead_proj > 0.0:
                aniso_boost = 1.38  # stronger repulsion in front of pedestrian's walking nose

        core_r = r_ego + ag.radius + 0.12
        norm = max(0.0, 1.0 - (dist - core_r * 0.65) / max(0.25, influence_r - core_r * 0.65))
        w = (norm ** 1.75) * aniso_boost

        # Radial repulsion
        rep_mag = params.k_repulse * base_v * 1.25 * w
        vx_sum += rx * rep_mag
        vz_sum += rz * rep_mag

        # Choose intelligent vortex rotation sign s_i in {+1, -1}
        # In XZ: +90 deg left-swirl of radial (rx, rz) is (rz, -rx)
        # Goal: pick swirl_sign so tangent_swirl aligns with preferred passing side.
        pref_x, pref_z = 0.0, 0.0
        if ag.is_crossing and ag.speed > 0.35:
            # Pass BEHIND crossing pedestrian (opposite their velocity)
            pref_x = -ag.vx
            pref_z = -ag.vz
        else:
            # Prefer wider corridor side; tie-break with Keep-Right (-left_normal)
            ag_lat = (ag.x - world.ego.x) * lnx + (ag.z - world.ego.z) * lnz
            if ag_lat > 0.15 and world.road.right_clear_m > r_ego + 0.35:
                pref_x, pref_z = -lnx, -lnz  # obstacle on left -> pass right
            elif ag_lat < -0.15 and world.road.left_clear_m > r_ego + 0.35:
                pref_x, pref_z = lnx, lnz    # obstacle on right -> pass left
            elif world.road.right_clear_m >= world.road.left_clear_m - 0.15:
                pref_x, pref_z = -lnx, -lnz  # Keep-Right social convention
            else:
                pref_x, pref_z = lnx, lnz

        # Test both tangential directions around obstacle and choose one that agrees with forward + pref
        cand1_x, cand1_z = rz, -rx
        cand2_x, cand2_z = -rz, rx
        score1 = (cand1_x * pref_x + cand1_z * pref_z) + 0.45 * (cand1_x * tx + cand1_z * tz)
        score2 = (cand2_x * pref_x + cand2_z * pref_z) + 0.45 * (cand2_x * tx + cand2_z * tz)
        swirl_x, swirl_z = (cand1_x, cand1_z) if score1 >= score2 else (cand2_x, cand2_z)

        vor_mag = params.w_vortex * base_v * 1.15 * w
        vx_sum += swirl_x * vor_mag
        vz_sum += swirl_z * vor_mag

    # 2. Emergent social group capsule repulsion (prevents cutting between chatting/walking pairs)
    for grp in world.groups:
        qx, qz = _closest_point_on_segment(px, pz, grp.ax, grp.az, grp.bx, grp.bz)
        dx = px - qx
        dz = pz - qz
        dist = math.hypot(dx, dz)
        infl = grp.radius + params.social_radius * 0.95
        if dist >= infl or dist < 1e-4:
            continue
        rx = dx / dist
        rz = dz / dist
        norm = max(0.0, 1.0 - (dist - grp.radius * 0.5) / max(0.25, infl - grp.radius * 0.5))
        w = norm ** 1.65

        # Strong outward push from the group chord
        rep_mag = params.k_repulse * base_v * 1.45 * w
        vx_sum += rx * rep_mag
        vz_sum += rz * rep_mag

        # Tangential wrap around the outer side of the group (away from corridor wall)
        grp_lat = (grp.cx - world.ego.x) * lnx + (grp.cz - world.ego.z) * lnz
        pref_x, pref_z = (-lnx, -lnz) if grp_lat >= 0.0 else (lnx, lnz)
        cand1_x, cand1_z = rz, -rx
        cand2_x, cand2_z = -rz, rx
        s1 = (cand1_x * pref_x + cand1_z * pref_z) + 0.5 * (cand1_x * tx + cand1_z * tz)
        s2 = (cand2_x * pref_x + cand2_z * pref_z) + 0.5 * (cand2_x * tx + cand2_z * tz)
        sx, sz = (cand1_x, cand1_z) if s1 >= s2 else (cand2_x, cand2_z)
        vor_mag = params.w_vortex * base_v * 1.25 * w
        vx_sum += sx * vor_mag
        vz_sum += sz * vor_mag

    return vx_sum, vz_sum
