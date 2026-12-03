"""20 Physically-Honest Modular Skills for CoaP v10 (zero GT, pure physical sensors).

Skills run in ascending priority order and compose smooth high-level parameters
(`v_max`, `lateral_bias`, `corridor_slack_m`, `social_radius`, `yield_wait`,
`stop_line_active`, `reverse_escape`) for the SmoothTrajectoryLatticePlanner &
independent SafetyShield.

Skill Library Architecture (20 Skills across 6 domains):
  [Cruise & Urban Speed]
    10  RouteGuidedCruiseSkill          - Smooth route-backbone cruise & terminal docking
    15  UrbanSpeedComplianceSkill       - Urban zone speed-limit compliance (nightmarket/market/school/plaza)
  [Coarse BEV Corridor & Visual Roadway Understanding]
    20  CoarseCorridorSidewalkSkill     - Continuous building-facade sidewalk centering inside coarse BEV corridors
    22  VisualRoadEdgeSidewalkSkill     - RGB dark-asphalt roadway vs paved sidewalk separation
    24  RoadwayVehicleBarrierSkill      - Observed motor-vehicle roadway caution guard
    28  VisualCrosswalkSeekSkill        - RGB zebra-stripe centroid alignment before street crossing
  [Weather & Geometry]
    32  AdverseWeatherSkill             - Low-traction / rain / fog / GPS-dropout cautious cruise
    36  TurnAnticipationSkill           - Corner-safe pre-deceleration & lookahead tightening
    40  SidewalkClutterSlalomSkill      - Proactive asymmetric slalom around sidewalk encroachments
    44  BlindOcclusionCreepSkill        - Blind corner / parked-van occlusion edge caution
  [Social & Dynamic Agents]
    56  CrossingFlowYieldSkill          - Perpendicular crossing pedestrian yield negotiation
    60  OncomingKeepRightSkill          - Early head-on keep-right passing lane establishment
    64  OvertakeSlowWalkerSkill         - Polite wide flank overtake of slower same-direction walkers
    68  FrontObstacleCourtesySkill      - Close-range personal-space & courtesy speed guard
    70  FlankShoulderGuardSkill         - Shoulder-grazing flanking pedestrian lateral guard
    72  StationaryCrowdGroupDetourSkill - Wide outer-edge O-space detour around groups & queues
    76  FastCyclistEvadeSkill           - High-priority 9.5m-horizon active oncoming cyclist sidestep & crossing yield
  [Hazards, Traffic Rules & Safe Recovery]
    82  WorkZoneAndWaterGuardSkill      - Visual construction zone bypass & rare-VLM hint fusion
    90  CrosswalkRuleSkill              - RED/YELLOW/GUARD/STOP_SIGN hold, cross-traffic yield & anti-linger
    100 SmartSafeRecoverySkill          - Pedestrian-safe progress-stall wide bypass recovery
"""
from __future__ import annotations

from nav_cap.skills.base import SkillRecord


def build_seed_skills() -> list[SkillRecord]:
    return [
        SkillRecord(
            name="RouteGuidedCruiseSkill",
            priority=10,
            category="cruise",
            description="Smooth route-backbone cruise with front-clearance tapering and gentle terminal docking.",
            version=11,
            origin="v11-rendered-speed-calibrated",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    v_max = 1.22
    if goal.checkpoints_remaining == 0 and goal.dist_m < 3.4:
        v_max = min(v_max, max(0.36, goal.dist_m * 0.44))
    if road.front_clear_m < 4.2:
        v_max = min(v_max, clip(0.38 + road.front_clear_m * 0.22, 0.38, 1.22))
    api.set_field_params(
        v_max=v_max,
        k_tangent=1.40,
        k_lane=1.55,
        k_boundary=2.10,
        k_repulse=1.25,
        w_vortex=1.00,
        social_radius=1.30,
        lateral_bias=0.0,
        lookahead_scale=1.0,
        corridor_slack_m=0.0,
        mode_tag="ROUTE_GUIDED_CRUISE",
        reason="Smooth route-guided urban cruise",
    )
    return True
''',
        ),
        SkillRecord(
            name="UrbanSpeedComplianceSkill",
            priority=15,
            category="cruise",
            description="Enforces realistic urban slow-zone speed compliance (nightmarkets, markets, schools, plazas, dense corridors) from pure geometry and pedestrian density without starving long routes.",
            version=11,
            origin="v11-rendered-speed-calibrated",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    agents = api.get_dynamic_agents(radius_m=9.5)
    p = api.current_params()
    peds = [a for a in agents if a.agent_type in ("PED", "BIKE")]
    n_peds = len(peds)
    narrow = road.corridor_width_m < 4.2 or min(road.left_clear_m, road.right_clear_m) < 1.50
    v_cap = 1.12
    if n_peds >= 4:
        v_cap = 0.88
    elif n_peds >= 2 or narrow:
        v_cap = 0.94
    elif n_peds >= 1:
        v_cap = 0.98
    if v_cap >= p.v_max:
        return False
    api.set_field_params(
        v_max=min(p.v_max, v_cap),
        mode_tag="URBAN_SPEED_COMPLIANCE",
        reason="Urban slow-zone & social corridor speed compliance",
    )
    return True
''',
        ),
        SkillRecord(
            name="CoarseCorridorSidewalkSkill",
            priority=20,
            category="corridor",
            description="In coarse or waypoint-only BEV corridors, gently prevents drift into wide open roadways using continuous building-facade LiDAR asymmetry without pushing off crosswalks.",
            version=9,
            origin="v9-round2-refined",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    tl = api.get_traffic_light()
    p = api.current_params()
    if road.mission_corridor_width_m <= 2.4:
        return False
    if goal.checkpoints_remaining == 0 and goal.dist_m < 4.5:
        api.set_field_params(
            corridor_slack_m=max(p.corridor_slack_m, 1.30),
            mode_tag="COARSE_GOAL_APPROACH",
            reason="Relax coarse corridor near destination",
        )
        return True
    if tl.crosswalk_detected or (road.next_turn_dist_m < 3.5 and abs(road.next_turn_angle_rad) > 0.50):
        api.set_field_params(
            corridor_slack_m=max(p.corridor_slack_m, 1.30),
            mode_tag="COARSE_JUNCTION_FLEX",
            reason="Flexible coarse corridor through junction or crosswalk",
        )
        return True
    lw = road.left_wall_dist_m
    rw = road.right_wall_dist_m
    cur_d = road.center_offset_m
    # Only gently pull back toward true sidewalk center (~2.35m from continuous facade) when drifting out
    # toward an unmistakable wide open roadway (>6.8m opposite) — never hug walls so tight we miss crosswalks!
    left_drifted = (2.65 < lw < 5.2) and (rw > 6.8) and (road.left_clear_m > 1.35)
    right_drifted = (2.65 < rw < 5.2) and (lw > 6.8) and (road.right_clear_m > 1.35)
    if left_drifted:
        err = min(1.10, lw - 2.35)
        desired = clip(cur_d + err * 0.65, -0.25, 1.35)
        api.set_field_params(
            v_max=min(p.v_max, 0.88),
            lateral_bias=desired,
            corridor_slack_m=max(p.corridor_slack_m, abs(desired) + 0.55),
            k_lane=0.85,
            mode_tag="COARSE_SIDEWALK_HUG",
            reason="Gently hold left sidewalk center inside coarse BEV corridor",
        )
        return True
    if right_drifted:
        err = min(1.10, rw - 2.35)
        desired = clip(cur_d - err * 0.65, -1.35, 0.25)
        api.set_field_params(
            v_max=min(p.v_max, 0.88),
            lateral_bias=desired,
            corridor_slack_m=max(p.corridor_slack_m, abs(desired) + 0.55),
            k_lane=0.85,
            mode_tag="COARSE_SIDEWALK_HUG",
            reason="Gently hold right sidewalk center inside coarse BEV corridor",
        )
        return True
    api.set_field_params(
        corridor_slack_m=max(p.corridor_slack_m, 1.15),
        k_lane=1.05,
        mode_tag="COARSE_CORRIDOR_FLEX",
        reason="Coarse BEV corridor adaptive sidewalk tracking",
    )
    return True
''',
        ),
        SkillRecord(
            name="VisualRoadEdgeSidewalkSkill",
            priority=22,
            category="vision",
            description="When RGB camera observes dark asphalt roadway on one lower flank and lighter paved sidewalk on the opposite flank inside a coarse BEV corridor, smoothly steers onto the paved sidewalk.",
            version=10,
            origin="v10-20skill-visual-flank",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    p = api.current_params()
    if tl.road_asphalt_side == 0 or tl.crosswalk_detected:
        return False
    if road.mission_corridor_width_m <= 2.4:
        return False
    if goal.checkpoints_remaining == 0 and goal.dist_m < 4.0:
        return False
    # road_asphalt_side == +1 means dark asphalt road on LEFT -> step RIGHT (-bias); -1 -> step LEFT (+bias)
    safe_dir = -1.0 if tl.road_asphalt_side > 0 else 1.0
    safe_clear = road.right_clear_m if safe_dir < 0 else road.left_clear_m
    if safe_clear < 1.15:
        return False
    desired = clip(road.center_offset_m + safe_dir * 0.72, -1.55, 1.55)
    api.set_field_params(
        v_max=min(p.v_max, 0.86),
        lateral_bias=desired,
        corridor_slack_m=max(p.corridor_slack_m, abs(desired) + 0.55),
        k_lane=0.82,
        mode_tag="VISUAL_SIDEWALK_KEEP",
        reason="Visually separate lighter paved sidewalk from dark asphalt roadway",
    )
    return True
''',
        ),
        SkillRecord(
            name="RoadwayVehicleBarrierSkill",
            priority=24,
            category="corridor",
            description="Monitors observed moving motor-vehicle traffic ahead and slows smoothly with expanded safety margin without pushing off sidewalks.",
            version=9,
            origin="v9-round2-refined",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    tl = api.get_traffic_light()
    p = api.current_params()
    if tl.crosswalk_detected:
        return False
    if road.veh_lane_ahead_m > 5.2:
        return False
    v_cap = clip(0.38 + 0.08 * road.veh_lane_ahead_m, 0.38, 0.68)
    api.set_field_params(
        v_max=min(p.v_max, v_cap),
        social_radius=max(p.social_radius, 1.55),
        mode_tag="ROADWAY_VEHICLE_BARRIER",
        reason="Cautious speed near observed motor-vehicle roadway ahead",
    )
    return True
''',
        ),
        SkillRecord(
            name="VisualCrosswalkSeekSkill",
            priority=28,
            category="corridor",
            description="When RGB detects zebra crosswalk stripes inside a coarse/waypoint-only BEV corridor, steers laterally toward the stripe centroid so crossings stay strictly on painted crosswalks.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    p = api.current_params()
    if not tl.crosswalk_detected or tl.dist_to_stop_line_m > 8.5:
        return False
    if road.mission_corridor_width_m <= 2.2 or abs(tl.crosswalk_center_u) < 0.12:
        return False
    # crosswalk_center_u < 0 means zebra stripes are to our LEFT (+lateral_bias)
    u_shift = clip(-tl.crosswalk_center_u * 1.40, -1.25, 1.25)
    target_bias = clip(road.center_offset_m + u_shift, -2.2, 2.2)
    api.set_field_params(
        v_max=min(p.v_max, 0.84),
        lateral_bias=target_bias,
        corridor_slack_m=max(p.corridor_slack_m, abs(target_bias) + 0.45),
        mode_tag="VISUAL_CROSSWALK_SEEK",
        reason="Align laterally onto visually detected zebra crosswalk stripes",
    )
    return True
''',
        ),
        SkillRecord(
            name="AdverseWeatherSkill",
            priority=32,
            category="weather",
            description="Reduces cruise speed and expands safety padding when traction drops or severe sensor dropout (>68% LiDAR dropout or GPS loss) indicates true rain, snow, or fog.",
            version=11,
            origin="v11-rendered-speed-calibrated",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    p = api.current_params()
    low_grip = ego.traction_est < 0.80
    heavy_dropout = ego.lidar_dropout_ratio > 0.68 or ego.gps_dropout_s > 1.8
    if not low_grip and not heavy_dropout:
        return False
    api.set_field_params(
        v_max=min(p.v_max, 0.80 if low_grip else 0.90),
        social_radius=max(p.social_radius, 1.45),
        lookahead_scale=0.85,
        mode_tag="WEATHER_CAUTIOUS_CRUISE",
        reason="Low traction or severe weather sensor dropout",
    )
    return True
''',
        ),
        SkillRecord(
            name="TurnAnticipationSkill",
            priority=36,
            category="geometry",
            description="Pre-decelerates smoothly ahead of sharp corners and tightens lookahead without fighting coarse sidewalk offsets prematurely.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    near_turn = road.next_turn_dist_m < 4.2 and abs(road.next_turn_angle_rad) > 0.42
    curved = max(road.curvature_ego, road.max_curvature) > 0.28
    if not near_turn and not curved:
        return False
    turn_mag = abs(road.next_turn_angle_rad) if near_turn else 0.65
    v_turn = clip(0.90 - 0.26 * turn_mag, 0.46, 0.82)
    keep_bias = p.lateral_bias if (road.mission_corridor_width_m > 2.4 and road.next_turn_dist_m > 2.6) else 0.0
    api.set_field_params(
        v_max=min(p.v_max, v_turn),
        k_lane=max(p.k_lane, 1.90 if road.mission_corridor_width_m <= 2.4 else 1.15),
        lateral_bias=keep_bias,
        lookahead_scale=0.72,
        mode_tag="TURN_ANTICIPATION",
        reason="Turn-by-turn smooth corner deceleration",
    )
    return True
''',
        ),
        SkillRecord(
            name="SidewalkClutterSlalomSkill",
            priority=40,
            category="geometry",
            description="Detects static sidewalk encroachments (cafe tables, planters, cones, bike racks, kiosks) early via front LiDAR cones and proactively slaloms around the clearer safe flank.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    p = api.current_params()
    if road.front_clear_m >= 2.65:
        return False
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.2:
        return False
    # Only fire for static clutter when no dynamic agent is directly ahead within 2.5m
    agents = api.get_dynamic_agents(radius_m=3.0)
    dyn_front = [a for a in agents if a.rel_forward > 0.05 and a.rel_forward < 2.55 and abs(a.rel_left) < 0.95]
    if dyn_front:
        return False
    fl = road.front_left_clear_m
    fr = road.front_right_clear_m
    lc = road.left_clear_m
    rc = road.right_clear_m
    score_l = fl + 0.45 * min(lc, 3.2) - (2.2 if road.veh_lane_side == 1 else 0.0)
    score_r = fr + 0.45 * min(rc, 3.2) - (2.2 if road.veh_lane_side == -1 else 0.0)
    go_left = score_l >= score_r
    if go_left and lc < 0.85 and rc >= 1.10:
        go_left = False
    elif (not go_left) and rc < 0.85 and lc >= 1.10:
        go_left = True
    step = 0.95 if road.mission_corridor_width_m > 2.4 else 0.64
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -2.35, 2.35) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    v_slalom = clip(0.42 + 0.14 * road.front_clear_m, 0.38, 0.68)
    api.set_field_params(
        v_max=min(p.v_max, v_slalom),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.78 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.65),
        k_lane=min(p.k_lane, 0.95),
        lookahead_scale=0.82,
        mode_tag="SIDEWALK_CLUTTER_SLALOM",
        reason="Proactive slalom around static sidewalk encroachment",
    )
    return True
''',
        ),
        SkillRecord(
            name="BlindOcclusionCreepSkill",
            priority=44,
            category="geometry",
            description="Reduces speed cautiously near blind corners or parked vans while preserving active slalom or sidewalk lateral offsets.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if not road.occlusion_edge_ahead or road.occlusion_dist_m > 3.4:
        return False
    api.set_field_params(
        v_max=min(p.v_max, 0.74),
        social_radius=max(p.social_radius, 1.40),
        mode_tag="OCCLUSION_CREEP",
        reason="Blind occlusion edge cautious approach",
    )
    return True
''',
        ),
        SkillRecord(
            name="FastCyclistEvadeSkill",
            priority=76,
            category="social",
            description="High-priority (above generic courtesy) 9.5m-horizon fast cyclist evasion: actively sidesteps oncoming cyclists instead of freezing in their lane, and yields to crossing cyclists.",
            version=9,
            origin="v9-round2-refined",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=9.5)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    bikes = [
        a for a in agents
        if (a.agent_type == "BIKE" or (a.agent_type == "PED" and a.speed > 1.80))
        and a.rel_forward > -0.5
        and a.rel_forward < 9.2
        and abs(a.rel_left) < 2.6
    ]
    if not bikes:
        return False
    b = bikes[0]
    if b.ttc_s > 3.6 and b.dist_m > 5.0:
        return False
    fx = sin(ego.yaw)
    fz = -cos(ego.yaw)
    lnx = -cos(ego.yaw)
    lnz = -sin(ego.yaw)
    v_fwd = b.vx * fx + b.vz * fz
    v_left = b.vx * lnx + b.vz * lnz
    # Crossing perpendicularly across our path -> hold cleanly so cyclist zips past in front!
    is_crossing = (abs(v_left) > abs(v_fwd) * 0.95) and (b.rel_left * v_left < -0.25)
    if is_crossing:
        must_wait = (b.ttc_s < 2.4 and b.dist_m < 6.5) or (b.surface_dist_m < 1.8 and abs(b.rel_left) < 1.8)
        api.set_field_params(
            v_max=0.0 if must_wait else min(p.v_max, 0.36),
            yield_wait=must_wait,
            social_radius=max(p.social_radius, 1.85),
            mode_tag="FAST_CYCLIST_EVADE",
            reason="Yield to perpendicularly crossing fast cyclist",
        )
        return True
    # Head-on / same-corridor fast cyclist -> NEVER freeze in their lane! Actively sidestep out of their line!
    want_left = b.rel_left <= 0.0
    if want_left and road.left_clear_m < 0.90 and road.right_clear_m >= 1.05:
        want_left = False
    elif (not want_left) and road.right_clear_m < 0.90 and road.left_clear_m >= 1.05:
        want_left = True
    step = 0.78 if road.mission_corridor_width_m <= 2.4 else 1.05
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if want_left else -step), -1.65, 1.65) if road.mission_corridor_width_m > 2.4 else (step if want_left else -step)
    api.set_field_params(
        v_max=min(max(p.v_max, 0.62), 0.76),
        yield_wait=False,
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.85 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.65),
        k_repulse=max(p.k_repulse, 2.30),
        social_radius=max(p.social_radius, 1.90),
        mode_tag="FAST_CYCLIST_EVADE",
        reason="Active lateral sidestep out of oncoming fast cyclist lane",
    )
    return True
''',
        ),
        SkillRecord(
            name="CrossingFlowYieldSkill",
            priority=56,
            category="social",
            description="Detects pedestrians crossing perpendicularly across the robot's path and smoothly slows or pauses so they pass cleanly ahead.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=5.8)
    ego = api.get_ego_state()
    p = api.current_params()
    lnx = -cos(ego.yaw)
    lnz = -sin(ego.yaw)
    crossers = []
    for a in agents:
        if a.agent_type not in ("PED", "BIKE"):
            continue
        if a.rel_forward < 0.15 or a.rel_forward > 4.8 or abs(a.rel_left) > 2.6:
            continue
        v_left = a.vx * lnx + a.vz * lnz
        moving_toward_path = (a.rel_left * v_left < -0.18) and (abs(v_left) > 0.35)
        if moving_toward_path:
            crossers.append(a)
    if not crossers:
        return False
    c = crossers[0]
    must_wait = (
        ego.stuck_duration_s < 2.2
        and (
            (c.ttc_s < 2.1 and c.dist_m < 3.4 and abs(c.rel_left) < 1.6)
            or (c.surface_dist_m < 1.35 and abs(c.rel_left) < 1.15)
        )
    )
    v_y = 0.0 if must_wait else min(p.v_max, clip(0.24 + 0.14 * c.surface_dist_m, 0.24, 0.58))
    api.set_field_params(
        v_max=v_y,
        yield_wait=must_wait,
        k_repulse=max(p.k_repulse, 1.75),
        social_radius=max(p.social_radius, 1.60),
        mode_tag="CROSSING_FLOW_YIELD",
        reason="Yield smoothly to perpendicularly crossing pedestrian",
    )
    return True
''',
        ),
        SkillRecord(
            name="OncomingKeepRightSkill",
            priority=60,
            category="social",
            description="Negotiates early keep-right (or safe wide flank) passing geometry with head-on oncoming pedestrians at 1.2-6.2m range.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=6.4)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    fx = sin(ego.yaw)
    fz = -cos(ego.yaw)
    oncoming = []
    for a in agents:
        if a.agent_type != "PED":
            continue
        if a.rel_forward < 1.1 or a.rel_forward > 6.2 or abs(a.rel_left) > 1.35:
            continue
        v_fwd = a.vx * fx + a.vz * fz
        if v_fwd < -0.30:
            oncoming.append(a)
    if not oncoming:
        return False
    a = oncoming[0]
    # Standard right-hand passing etiquette unless blocked by wall or vehicle roadway
    prefer_right = (a.rel_left >= -0.20)
    if prefer_right and (road.right_clear_m < 1.05 or road.veh_lane_side == -1):
        prefer_right = False
    elif (not prefer_right) and (road.left_clear_m < 1.05 or road.veh_lane_side == 1):
        prefer_right = True
    step = 0.44 if road.mission_corridor_width_m <= 2.4 else 0.72
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (-step if prefer_right else step), -2.35, 2.35) if road.mission_corridor_width_m > 2.4 else (-step if prefer_right else step)
    api.set_field_params(
        v_max=min(p.v_max, 0.70),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.42 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.45),
        social_radius=max(p.social_radius, 1.55),
        mode_tag="ONCOMING_KEEP_RIGHT",
        reason="Early keep-right negotiation with oncoming pedestrian",
    )
    return True
''',
        ),
        SkillRecord(
            name="OvertakeSlowWalkerSkill",
            priority=64,
            category="social",
            description="Avoids tailgating inside personal space behind slower same-direction pedestrians by executing a polite wide flank pass.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=4.6)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    fx = sin(ego.yaw)
    fz = -cos(ego.yaw)
    slow_ahead = []
    for a in agents:
        if a.agent_type != "PED":
            continue
        if a.rel_forward < 0.65 or a.rel_forward > 4.0 or abs(a.rel_left) > 0.95:
            continue
        v_fwd = a.vx * fx + a.vz * fz
        if -0.10 <= v_fwd <= 0.78:
            slow_ahead.append(a)
    if not slow_ahead:
        return False
    a = slow_ahead[0]
    go_left = (a.rel_left <= 0.15)
    if go_left and (road.left_clear_m < 1.10 or road.veh_lane_side == 1):
        go_left = False
    elif (not go_left) and (road.right_clear_m < 1.10 or road.veh_lane_side == -1):
        go_left = True
    step = 0.54 if road.mission_corridor_width_m <= 2.4 else 0.85
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -2.35, 2.35) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    api.set_field_params(
        v_max=min(p.v_max, 0.74),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.50 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.50),
        social_radius=max(p.social_radius, 1.55),
        mode_tag="OVERTAKE_SLOW_WALKER",
        reason="Polite wide overtake of slower pedestrian ahead",
    )
    return True
''',
        ),
        SkillRecord(
            name="FrontObstacleCourtesySkill",
            priority=68,
            category="social",
            description="Close-range social courtesy guard keeping speed below 0.72 m/s, yielding to moving pedestrians, and gliding politely around standing blockers.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=5.5)
    road = api.get_road_geometry()
    ego = api.get_ego_state()
    p = api.current_params()
    front = [a for a in agents if a.agent_type == "PED" and a.rel_forward > 0.05 and a.rel_forward < 4.6 and abs(a.rel_left) < 1.55]
    if not front:
        return False
    nearest = front[0]
    v_soc = clip(0.26 + 0.13 * nearest.surface_dist_m, 0.24, 0.70)
    if nearest.ttc_s < 2.2:
        v_soc = min(v_soc, 0.36)
    bias = p.lateral_bias
    if abs(nearest.rel_left) < 1.05 and nearest.dist_m < 4.0:
        want_left = nearest.rel_left <= 0.0
        step = 0.44 if road.mission_corridor_width_m <= 2.4 else 0.72
        base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
        if want_left and road.left_clear_m >= 1.05:
            bias = clip(base_d + step, -1.65, 1.65) if road.mission_corridor_width_m > 2.4 else step
        elif (not want_left) and road.right_clear_m >= 1.05:
            bias = clip(base_d - step, -1.65, 1.65) if road.mission_corridor_width_m > 2.4 else -step
    is_moving = nearest.speed > 0.20 or nearest.ttc_s < 1.75
    must_wait = (
        is_moving
        and ego.stuck_duration_s < 3.0
        and (
            (nearest.surface_dist_m < 1.32 and abs(nearest.rel_left) < 0.92 and nearest.rel_forward > 0.05)
            or (nearest.ttc_s < 1.85 and nearest.surface_dist_m < 2.00 and abs(nearest.rel_left) < 0.98)
        )
    )
    if (not is_moving or ego.stuck_duration_s >= 3.0) and nearest.surface_dist_m < 1.45:
        v_soc = min(v_soc, 0.38)
    api.set_field_params(
        v_max=min(p.v_max, 0.0 if must_wait else v_soc),
        yield_wait=p.yield_wait or must_wait,
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.46 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.50),
        k_repulse=max(p.k_repulse, 1.75),
        social_radius=max(p.social_radius, 1.55),
        mode_tag="FRONT_SOCIAL_COURTESY",
        reason="Close-range social courtesy yield and personal-space guard",
    )
    return True
''',
        ),
        SkillRecord(
            name="FlankShoulderGuardSkill",
            priority=70,
            category="social",
            description="Protects against close shoulder-grazing pedestrians walking alongside or slightly ahead of the robot's flanks by smoothly nudging away into open opposite space.",
            version=10,
            origin="v10-20skill-visual-flank",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=2.2)
    road = api.get_road_geometry()
    p = api.current_params()
    flankers = [
        a for a in agents
        if a.agent_type in ("PED", "BIKE")
        and -0.25 <= a.rel_forward <= 0.95
        and abs(a.rel_left) < 1.18
        and a.surface_dist_m < 0.92
    ]
    if not flankers:
        return False
    f = flankers[0]
    go_left = f.rel_left <= 0.0
    safe_clear = road.left_clear_m if go_left else road.right_clear_m
    if safe_clear < 0.85:
        # Tight flank on both sides: slow or pause rather than scraping shoulders!
        api.set_field_params(
            v_max=0.0 if f.surface_dist_m < 0.58 else min(p.v_max, 0.24),
            yield_wait=f.surface_dist_m < 0.58,
            mode_tag="FLANK_SHOULDER_GUARD",
            reason="Pause in narrow pinch beside flanking pedestrian",
        )
        return True
    step = 0.52 if road.mission_corridor_width_m <= 2.4 else 0.75
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -1.65, 1.65) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    api.set_field_params(
        v_max=min(p.v_max, 0.34 if f.surface_dist_m < 0.68 else 0.48),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.58 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.55),
        k_repulse=max(p.k_repulse, 2.05),
        social_radius=max(p.social_radius, 1.65),
        mode_tag="FLANK_SHOULDER_GUARD",
        reason="Nudge smoothly away from shoulder-grazing flanking pedestrian",
    )
    return True
''',
        ),
        SkillRecord(
            name="StationaryCrowdGroupDetourSkill",
            priority=72,
            category="social",
            description="Detects emergent chatting circles, queues, and dense stationary pedestrian clusters and routes cleanly around their outer O-space boundary to prevent group-cut violations.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    groups = api.get_social_groups(radius_m=7.0)
    agents = api.get_dynamic_agents(radius_m=5.8)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    lnx = -cos(ego.yaw)
    lnz = -sin(ego.yaw)
    target_left = None
    if groups:
        g = groups[0]
        target_left = (g.cx - ego.x) * lnx + (g.cz - ego.z) * lnz
    else:
        cluster = [a for a in agents if a.agent_type == "PED" and a.rel_forward > 0.2 and a.rel_forward < 5.2 and abs(a.rel_left) < 1.85 and a.speed < 0.45]
        if len(cluster) >= 2:
            target_left = sum(a.rel_left for a in cluster) / float(len(cluster))
    if target_left is None:
        return False
    go_left = target_left <= 0.0
    if go_left and (road.left_clear_m < 1.10 or road.veh_lane_side == 1):
        go_left = False
    elif (not go_left) and (road.right_clear_m < 1.10 or road.veh_lane_side == -1):
        go_left = True
    step = 0.62 if road.mission_corridor_width_m <= 2.4 else 1.05
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -2.35, 2.35) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    api.set_field_params(
        v_max=min(p.v_max, 0.54),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.72 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.65),
        k_repulse=max(p.k_repulse, 1.95),
        social_radius=max(p.social_radius, 1.75),
        mode_tag="FRONT_CLUSTER_DETOUR",
        reason="Wide outer-edge O-space detour around pedestrian group or queue",
    )
    return True
''',
        ),
        SkillRecord(
            name="WorkZoneAndWaterGuardSkill",
            priority=82,
            category="hazard",
            description="Safely routes around visually detected construction cones/barriers using front-cone clearance and applies rare-VLM semantic side guidance when present.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    vlm = api.get_vlm_fact()
    p = api.current_params()
    if tl.work_zone_ahead:
        score_l = road.front_left_clear_m + 0.4 * min(road.left_clear_m, 3.0) - (2.0 if road.veh_lane_side == 1 else 0.0)
        score_r = road.front_right_clear_m + 0.4 * min(road.right_clear_m, 3.0) - (2.0 if road.veh_lane_side == -1 else 0.0)
        go_left = score_l >= score_r
        step = 0.58 if road.mission_corridor_width_m <= 2.4 else 0.95
        base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
        bias = clip(base_d + (step if go_left else -step), -2.2, 2.2) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
        api.set_field_params(
            v_max=min(p.v_max, 0.54),
            lateral_bias=bias,
            corridor_slack_m=max(p.corridor_slack_m, 0.75 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.60),
            mode_tag="WORK_ZONE_BYPASS",
            reason="Cautious flank bypass of visually detected work zone",
        )
        return True
    if vlm is not None and vlm.suggested_side in ("LEFT", "RIGHT") and vlm.confidence >= 0.65:
        step = 0.45 if road.mission_corridor_width_m <= 2.4 else 0.85
        bias = step if vlm.suggested_side == "LEFT" else -step
        api.set_field_params(
            v_max=min(p.v_max, 0.70),
            lateral_bias=bias,
            corridor_slack_m=max(p.corridor_slack_m, 0.55),
            mode_tag="VLM_SEMANTIC_HINT",
            reason="Apply rare-VLM semantic side hint",
        )
        return True
    return False
''',
        ),
        SkillRecord(
            name="CrosswalkRuleSkill",
            priority=90,
            category="traffic",
            description="Enforces RED/YELLOW/GUARD_CLOSED signals, STOP_SIGN mandatory curb stops, cross-traffic yield gaps, and brisk anti-linger crosswalk clearance.",
            version=8,
            origin="v8-urban-understanding",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    p = api.current_params()

    if tl.state in ("RED", "YELLOW", "GUARD_CLOSED") and tl.confidence >= 0.48 and 0.0 <= tl.dist_to_stop_line_m < 10.5:
        hold = (tl.dist_to_stop_line_m < 3.0) or (tl.crosswalk_detected and tl.dist_to_stop_line_m < 3.4)
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if hold else 0.50),
            stop_line_active=True,
            stop_line_dist_m=tl.dist_to_stop_line_m,
            full_stop_hold=hold,
            mode_tag="CROSSWALK_RED_STOP",
            reason="Hold before signalized crosswalk or crossing guard",
        )
        return True

    if tl.state == "STOP_SIGN" and not tl.stop_sign_cleared and 0.0 <= tl.dist_to_stop_line_m < 8.5:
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
        wait = tl.cross_traffic_gap_s < 2.6 and tl.dist_to_stop_line_m < 3.6
        api.set_field_params(
            v_max=min(p.v_max, 0.0 if wait else 0.58),
            stop_line_active=True,
            stop_line_dist_m=tl.dist_to_stop_line_m,
            yield_wait=wait,
            mode_tag="UNSIGNALIZED_TRAFFIC_YIELD",
            reason="Yield to incoming cross-traffic vehicles",
        )
        return True

    if tl.crosswalk_detected:
        # Anti-linger: once cleared/green, cross briskly at 1.04 m/s (under crossing speed cap!) whenever path is open
        agents = api.get_dynamic_agents(radius_m=2.2)
        ped_close = any(a.rel_forward > 0.0 and abs(a.rel_left) < 1.15 for a in agents)
        if road.front_clear_m > 2.0 and not ped_close:
            v_cw = min(max(p.v_max, 1.02), 1.06)
            tag = "CROSSWALK_BRISK_CLEAR"
            why = "Cross clear crosswalk briskly to prevent crosswalk-linger"
        else:
            v_cw = min(p.v_max, 0.90)
            tag = "CROSSWALK_CAUTIOUS_PASS"
            why = "Stay aligned and under crosswalk speed cap"
        api.set_field_params(
            v_max=v_cw,
            mode_tag=tag,
            reason=why,
        )
        return True
    return False
''',
        ),
        SkillRecord(
            name="SmartSafeRecoverySkill",
            priority=100,
            category="recovery",
            description="Pedestrian-safe 2-phase unstuck and wide bypass recovery when stalled > 2.3s by static clutter or standing blockers, never reversing near humans or overriding yields.",
            version=9,
            origin="v9-round2-refined",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    goal = api.get_nav_goal()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.0:
        return False
    if ego.stuck_duration_s < 2.3:
        return False
    agents = api.get_dynamic_agents(radius_m=2.8)
    # NEVER lunge forward or cancel safety yield when any moving pedestrian/bike/vehicle is ahead!
    moving_front = [
        a for a in agents
        if a.rel_forward > 0.0 and abs(a.rel_left) < 1.05 and (a.speed > 0.18 or a.agent_type in ("BIKE", "VEH"))
    ]
    if moving_front:
        return False
    any_close_human = any(a.agent_type in ("PED", "BIKE") and a.dist_m < 1.85 for a in agents)
    near_static_ped = [a for a in agents if a.rel_forward > 0.0 and abs(a.rel_left) < 1.05]
    if near_static_ped:
        blk = near_static_ped[0]
        go_left = blk.rel_left <= 0.0
    else:
        score_l = road.front_left_clear_m + 0.5 * road.left_clear_m
        score_r = road.front_right_clear_m + 0.5 * road.right_clear_m
        go_left = score_l >= score_r
    if go_left and road.left_clear_m < 0.95 and road.right_clear_m >= 1.15:
        go_left = False
    elif (not go_left) and road.right_clear_m < 0.95 and road.left_clear_m >= 1.15:
        go_left = True
    step = 0.72 if road.mission_corridor_width_m <= 2.4 else 1.00
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -1.65, 1.65) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    # Reverse ONLY when stalled >= 2.7s AND strictly zero humans within 1.85m!
    need_rev = (ego.stuck_duration_s >= 2.7) and (not any_close_human)
    v_rec = 0.36 if near_static_ped else 0.58
    api.set_field_params(
        v_max=min(max(p.v_max, v_rec), 0.60 if not near_static_ped else 0.38),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.90 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.75),
        k_lane=0.80,
        reverse_escape=need_rev,
        mode_tag="ANTI_FREEZE_RECOVERY",
        reason="Pedestrian-safe wide bypass recovery from stall",
    )
    return True
''',
        ),
    ]
