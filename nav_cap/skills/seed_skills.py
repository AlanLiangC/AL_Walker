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
    v_max = 1.36
    if goal.checkpoints_remaining == 0 and goal.dist_m < 3.2:
        v_max = min(v_max, max(0.35, goal.dist_m * 0.45))
    # Smoothly cap speed when front LiDAR corridor narrows
    if road.front_clear_m < 4.0:
        v_max = min(v_max, clip(0.36 + road.front_clear_m * 0.24, 0.36, 1.36))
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
    # Gentle sidewalk-safe lateral glide opposite the pedestrian (lattice corridor gate guards outer edges!)
    bias = 0.0
    if abs(nearest.rel_left) < 0.95 and nearest.dist_m < 4.2:
        want_left = nearest.rel_left <= 0.0
        if want_left and road.left_clear_m >= 1.15:
            bias = 0.32
        elif (not want_left) and road.right_clear_m >= 1.15:
            bias = -0.32
        elif road.left_clear_m >= 1.15:
            bias = 0.26
        elif road.right_clear_m >= 1.15:
            bias = -0.26
    ego = api.get_ego_state()
    # Yield-wait ONLY for actively moving oncoming/crossing pedestrians when we haven't already waited >2.0s;
    # if a pedestrian is standing still or we've waited >=2.0s, smoothly transition into a polite bypass crawl!
    is_moving_ped = nearest.speed > 0.24 or nearest.ttc_s < 1.65
    must_wait = (
        is_moving_ped
        and ego.stuck_duration_s < 2.0
        and (
            (nearest.surface_dist_m < 1.20 and abs(nearest.rel_left) < 0.85 and nearest.rel_forward > 0.05)
            or (nearest.ttc_s < 1.75 and nearest.surface_dist_m < 1.80 and abs(nearest.rel_left) < 0.92)
        )
    )
    if (not is_moving_ped or ego.stuck_duration_s >= 2.0) and nearest.surface_dist_m < 1.35:
        v_soc = min(v_soc, 0.42)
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

    if tl.state in ("RED", "YELLOW", "GUARD_CLOSED") and tl.confidence >= 0.48 and 0.0 <= tl.dist_to_stop_line_m < 10.5:
        hold = (tl.dist_to_stop_line_m < 3.0) or (tl.crosswalk_detected and tl.dist_to_stop_line_m < 3.4)
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if hold else 0.52),
            stop_line_active=True,
            stop_line_dist_m=tl.dist_to_stop_line_m,
            full_stop_hold=hold,
            mode_tag="CROSSWALK_RED_STOP",
            reason="Hold before signalized crosswalk",
        )
        return True

    if tl.state == "STOP_SIGN" and not tl.stop_sign_cleared and 0.0 <= tl.dist_to_stop_line_m < 8.5:
        # Decelerate smoothly to a slow creep from 8.5m down to 1.28m, then execute mandatory full stop
        # strictly inside the <1.8m curb stop box (prevents early-stop false clearing before reaching curb!)
        hold = tl.dist_to_stop_line_m < 1.28
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if hold else 0.42),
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
            description="Smart 2-phase unstuck & reverse-and-bypass recovery whenever stalled > 1.9s (excluding traffic-rule holds).",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    goal = api.get_nav_goal()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.0:
        return False
    if ego.stuck_duration_s < 1.9:
        return False
    # Wait politely up to 2.5s ONLY if a moving pedestrian is actively crossing our front path;
    # for stationary blockers/pedestrians or any stall >= 2.5s, initiate clean backup-and-bypass!
    moving_peds = [
        a for a in api.get_dynamic_agents(radius_m=2.2)
        if a.rel_forward > 0.0 and abs(a.rel_left) < 1.0 and a.speed > 0.25
    ]
    if moving_peds and ego.stuck_duration_s < 2.5:
        return False
    near_peds = [a for a in api.get_dynamic_agents(radius_m=2.0) if a.rel_forward > 0.0 and abs(a.rel_left) < 1.0]
    # Pick bias strictly AWAY from the nearest blocking agent if present, otherwise toward the wider flank
    if near_peds:
        blk = near_peds[0]
        bias = 0.45 if blk.rel_left <= 0.0 else -0.45
    else:
        bias = 0.45 if road.left_clear_m >= road.right_clear_m else -0.45
    # Allow controlled rear-safe backup whenever stalled >= 2.1s (lattice checks rear clearance & obstacle geometry!)
    need_rev = ego.stuck_duration_s >= 2.1
    v_rec = 0.45 if near_peds else 0.65
    api.set_field_params(
        v_max=min(max(p.v_max, v_rec), 0.68 if not near_peds else 0.48),
        yield_wait=False,
        lateral_bias=bias,
        k_lane=0.85,
        reverse_escape=need_rev,
        mode_tag="ANTI_FREEZE_RECOVERY",
        reason="Smart backup-and-bypass recovery from stall or static/standing blocker",
    )
    return True
''',
        ),
    ]
