"""8 Physically-Honest Seed Skills for Route-Guided Smooth Trajectory Lattice (zero GT, no omniscient 360-deg assumptions).

Skills modulate high-level navigation parameters (v_max, corridor adherence,
clearance margin, gentle side preference, crosswalk gate, recovery) strictly
from front-hemisphere physical observations (LiDAR, Depth, RGB, IMU, GPS, Route).
"""
from __future__ import annotations

from nav_cap.skills.base import SkillRecord


def build_seed_skills() -> list[SkillRecord]:
    return [
        SkillRecord(
            name="RouteGuidedCruiseSkill",
            priority=10,
            category="cruise",
            description="Smooth route-backbone cruise staying squarely centered on the verified sidewalk corridor with urban speed compliance.",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    # Stay centered on verified sidewalk route (0.0 bias prevents curb/roadway clipping)
    v_max = 1.12
    if goal.checkpoints_remaining == 0 and goal.dist_m < 3.0:
        v_max = min(v_max, max(0.32, goal.dist_m * 0.42))
    # Smoothly cap speed when front LiDAR corridor narrows
    if road.front_clear_m < 3.5:
        v_max = min(v_max, clip(0.38 + road.front_clear_m * 0.22, 0.38, 1.12))
    api.set_field_params(
        v_max=v_max,
        k_tangent=1.40,
        k_lane=1.60,
        k_boundary=2.10,
        k_repulse=1.20,
        w_vortex=1.00,
        social_radius=1.25,
        lateral_bias=0.0,
        lookahead_scale=1.0,
        mode_tag="ROUTE_GUIDED_CRUISE",
        reason="Smooth route-guided sidewalk cruise",
    )
    return True
''',
        ),
        SkillRecord(
            name="AdverseWeatherSkill",
            priority=20,
            category="weather",
            description="Reduces cruise speed and expands safety padding when traction drops or LiDAR/GPS dropout increases in rain, snow, or fog.",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    p = api.current_params()
    low_grip = ego.traction_est < 0.80
    heavy_dropout = ego.lidar_dropout_ratio > 0.42 or ego.gps_dropout_s > 1.5
    if not low_grip and not heavy_dropout:
        return False
    api.set_field_params(
        v_max=min(p.v_max, 0.80 if low_grip else 0.86),
        social_radius=max(p.social_radius, 1.40),
        lookahead_scale=0.85,
        mode_tag="WEATHER_CAUTIOUS_CRUISE",
        reason="Low traction or weather sensor dropout",
    )
    return True
''',
        ),
        SkillRecord(
            name="TurnAnticipationSkill",
            priority=30,
            category="geometry",
            description="Uses turn-by-turn route guidance to pre-decelerate smoothly ahead of sharp corners and tighten corridor adherence.",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    near_turn = road.next_turn_dist_m < 4.0 and abs(road.next_turn_angle_rad) > 0.45
    curved = max(road.curvature_ego, road.max_curvature) > 0.28
    if not near_turn and not curved:
        return False
    turn_mag = abs(road.next_turn_angle_rad) if near_turn else 0.65
    v_turn = clip(0.95 - 0.28 * turn_mag, 0.48, 0.86)
    api.set_field_params(
        v_max=min(p.v_max, v_turn),
        k_lane=max(p.k_lane, 2.20),
        lateral_bias=0.0,
        lookahead_scale=0.72,
        mode_tag="TURN_ANTICIPATION",
        reason="Turn-by-turn smooth corner deceleration",
    )
    return True
''',
        ),
        SkillRecord(
            name="BlindOcclusionCreepSkill",
            priority=40,
            category="geometry",
            description="Slows smoothly when front LiDAR reveals a sharp near-field occlusion edge (blind corner or parked vehicle).",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if not road.occlusion_edge_ahead or road.occlusion_dist_m > 3.6:
        return False
    api.set_field_params(
        v_max=min(p.v_max, 0.78),
        social_radius=max(p.social_radius, 1.38),
        mode_tag="OCCLUSION_CREEP",
        reason="Blind occlusion edge cautious approach",
    )
    return True
''',
        ),
        SkillRecord(
            name="FrontObstacleCourtesySkill",
            priority=55,
            category="social",
            description="Uses multi-modal Open-Vocab Vision + LiDAR tracking to yield below 0.88 m/s and glide gently around visible pedestrians within the safe sidewalk.",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=6.5)
    road = api.get_road_geometry()
    p = api.current_params()
    front = [a for a in agents if a.rel_forward > 0.10 and a.rel_forward < 5.5 and abs(a.rel_left) < 1.65]
    if not front:
        return False
    nearest = front[0]
    # Keep speed strictly below social personal-space / no-yield threshold (0.88 m/s)
    v_soc = clip(0.28 + 0.13 * nearest.surface_dist_m, 0.24, 0.72)
    if nearest.ttc_s < 2.2:
        v_soc = min(v_soc, 0.36)
    # Gentle sidewalk-safe lateral glide opposite the pedestrian (never into >5.5m open street!)
    bias = 0.0
    if abs(nearest.rel_left) < 0.95 and nearest.dist_m < 4.2:
        want_left = nearest.rel_left <= 0.0
        if want_left and 1.15 <= road.left_clear_m <= 5.2:
            bias = 0.30
        elif (not want_left) and 1.15 <= road.right_clear_m <= 5.2:
            bias = -0.30
        elif 1.15 <= road.left_clear_m <= 5.2:
            bias = 0.26
        elif 1.15 <= road.right_clear_m <= 5.2:
            bias = -0.26
    ego = api.get_ego_state()
    # Yield-wait ONLY for moving oncoming/crossing pedestrians when we haven't already stalled >2.2s;
    # for stationary standing pedestrians, glide smoothly around them rather than deadlocking forever!
    is_moving_ped = nearest.speed > 0.22 or nearest.ttc_s < 1.6
    must_wait = (
        is_moving_ped
        and ego.stuck_duration_s < 2.2
        and (
            (nearest.surface_dist_m < 1.05 and abs(nearest.rel_left) < 0.78 and nearest.rel_forward > 0.08)
            or (nearest.ttc_s < 1.5 and nearest.surface_dist_m < 1.55 and abs(nearest.rel_left) < 0.85)
        )
    )
    if not is_moving_ped and nearest.surface_dist_m < 1.2:
        v_soc = min(v_soc, 0.36)
    api.set_field_params(
        v_max=min(p.v_max, 0.0 if must_wait else v_soc),
        yield_wait=must_wait,
        lateral_bias=bias,
        k_repulse=max(p.k_repulse, 1.65),
        social_radius=max(p.social_radius, 1.50),
        mode_tag="FRONT_SOCIAL_COURTESY",
        reason="Multi-modal social courtesy yield & sidewalk-safe glide",
    )
    return True
''',
        ),
        SkillRecord(
            name="FrontClusterDetourSkill",
            priority=70,
            category="social",
            description="Detects emergent social groups (co-moving or visually-confirmed chatting pairs) and glides smoothly around their outer edge to avoid group-cut violations.",
            source_code='''def apply_skill(api):
    groups = api.get_social_groups(radius_m=6.5)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    if not groups:
        return False
    g = groups[0]
    # Project group centroid into ego left axis
    lnx = -cos(ego.yaw)
    lnz = -sin(ego.yaw)
    g_left = (g.cx - ego.x) * lnx + (g.cz - ego.z) * lnz
    bias = 0.0
    if g_left <= 0.0 and 1.2 <= road.left_clear_m <= 5.2:
        bias = 0.34
    elif g_left > 0.0 and 1.2 <= road.right_clear_m <= 5.2:
        bias = -0.34
    api.set_field_params(
        v_max=min(p.v_max, 0.50),
        lateral_bias=bias,
        k_repulse=max(p.k_repulse, 1.85),
        social_radius=max(p.social_radius, 1.65),
        mode_tag="FRONT_CLUSTER_DETOUR",
        reason="Route smoothly around emergent pedestrian social group",
    )
    return True
''',
        ),
        SkillRecord(
            name="CrosswalkRuleSkill",
            priority=90,
            category="traffic",
            description="Enforces visually observed signals (RED/YELLOW/GUARD_CLOSED), STOP_SIGN hold, work zones, and LiDAR cross-traffic yield gaps.",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    vlm = api.get_vlm_fact()
    p = api.current_params()

    if tl.work_zone_ahead:
        # Let the 3D-Depth + Open-Vocab lattice smoothly curve around cones/barriers without steering into open street
        api.set_field_params(
            v_max=min(p.v_max, 0.58),
            lateral_bias=0.0,
            mode_tag="WORK_ZONE_BYPASS",
            reason="Cautious lattice bypass of visually detected work zone",
        )
        return True

    if tl.state in ("RED", "YELLOW", "GUARD_CLOSED") and tl.confidence >= 0.48 and 0.0 <= tl.dist_to_stop_line_m < 9.5:
        hold = tl.dist_to_stop_line_m < 2.2
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if hold else 0.58),
            stop_line_active=True,
            stop_line_dist_m=tl.dist_to_stop_line_m,
            full_stop_hold=hold,
            mode_tag="CROSSWALK_RED_STOP",
            reason="Hold before signalized crosswalk",
        )
        return True

    if tl.state == "STOP_SIGN" and not tl.stop_sign_cleared and 0.0 <= tl.dist_to_stop_line_m < 5.5:
        hold = tl.dist_to_stop_line_m < 1.75
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if hold else 0.46),
            stop_line_active=True,
            stop_line_dist_m=tl.dist_to_stop_line_m,
            full_stop_hold=hold,
            mode_tag="STOP_SIGN_HOLD",
            reason="Mandatory curb full stop at stop sign / unsignalized crosswalk",
        )
        return True

    if tl.state == "YIELD_TRAFFIC" and tl.dist_to_stop_line_m < 7.5:
        wait = tl.cross_traffic_gap_s < 2.5 and tl.dist_to_stop_line_m < 3.4
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if wait else 0.60),
            stop_line_active=True,
            stop_line_dist_m=tl.dist_to_stop_line_m,
            yield_wait=wait,
            mode_tag="UNSIGNALIZED_TRAFFIC_YIELD",
            reason="Yield to incoming cross-traffic vehicles",
        )
        return True

    if tl.crosswalk_detected:
        api.set_field_params(
            v_max=min(p.v_max, 0.90),
            lateral_bias=0.0,
            mode_tag="CROSSWALK_CAUTIOUS_PASS",
            reason="Stay centered & under crosswalk speed cap",
        )
        return True

    if vlm is not None and vlm.suggested_side in ("LEFT", "RIGHT") and vlm.confidence >= 0.65:
        bias = 0.36 if vlm.suggested_side == "LEFT" else -0.36
        api.set_field_params(
            v_max=min(p.v_max, 0.72),
            lateral_bias=bias,
            mode_tag="VLM_SEMANTIC_HINT",
            reason="Apply rare-VLM semantic side hint",
        )
        return True
    return False
''',
        ),
        SkillRecord(
            name="AntiFreezeRecoverySkill",
            priority=100,
            category="recovery",
            description="Gentle recovery maneuver only when genuinely stuck (non-waiting) for > 2.8 seconds.",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    goal = api.get_nav_goal()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.2:
        return False
    if ego.stuck_duration_s < 2.6:
        return False
    # Never trigger aggressive bypass into close front pedestrians; wait politely instead
    near_peds = [a for a in api.get_dynamic_agents(radius_m=2.0) if a.rel_forward > 0.0 and abs(a.rel_left) < 1.0]
    if near_peds:
        return False
    # Prefer bounded sidewalk clearance (1.1..5.0m) over open roadway (>5.5m)
    if 1.1 <= road.left_clear_m <= 5.0 and road.right_clear_m > 5.5:
        bias = 0.38
    elif 1.1 <= road.right_clear_m <= 5.0 and road.left_clear_m > 5.5:
        bias = -0.38
    else:
        bias = 0.38 if road.left_clear_m >= road.right_clear_m else -0.38
    need_rev = ego.stuck_duration_s > 4.2 and road.front_clear_m < 0.95
    api.set_field_params(
        v_max=max(p.v_max, 0.62),
        lateral_bias=bias,
        k_lane=1.0,
        reverse_escape=need_rev,
        mode_tag="ANTI_FREEZE_RECOVERY",
        reason="Stuck recovery maneuver",
    )
    return True
''',
        ),
    ]
