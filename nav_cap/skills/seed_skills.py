"""The 34 seed skills for CoaP.

Skills run in ascending priority order and compose smooth high-level parameters
(`v_max`, `lateral_bias`, `corridor_slack_m`, `social_radius`, `yield_wait`,
`stop_line_active`, `reverse_escape`, `exploration_temp`, `horizon_scale`,
`commit_s`, `taboo_weight`) for the Multi-Horizon Legal-Set Trajectory Lattice &
independent SafetyShield.

Skill library:
  [Cruise, Speed & Natural Legal Exploration]
    10  RouteGuidedCruiseSkill          - Smooth route-backbone cruise & terminal docking
    15  UrbanSpeedComplianceSkill       - Urban zone speed-limit compliance (nightmarket/market/school/plaza)
    18  NaturalLegalExplorationSkill    - Everyday human-like legal-set stochastic variability in wide corridors
  [Coarse BEV Corridor & Visual Roadway Understanding]
    20  CoarseCorridorSidewalkSkill     - Continuous building-facade sidewalk centering inside coarse BEV corridors
    22  VisualRoadEdgeSidewalkSkill     - RGB dark-asphalt roadway vs paved sidewalk separation
    24  RoadwayVehicleBarrierSkill      - Observed motor-vehicle roadway caution guard
    26  SidewalkBoundaryMarginSkill     - Proactive safe-margin cushion away from close single-sided walls/NavMesh edges
    28  VisualCrosswalkSeekSkill        - RGB zebra-stripe centroid alignment before street crossing
  [Online Mapping, Topology & Indoor Navigation]
    25  OnlineSemanticAStarSkill       - Follow an observed semantic A* corridor
    29  SemanticSurfaceGuardSkill      - Slow down or steer away from hazardous surfaces
    30  CrosswalkIntersectionTopologySkill - Track verified pedestrian surfaces through intersections
    31  CrosswalkCornerAlignmentSkill  - Tighten execution around sharp crosswalk corners
    33  AntiLoopTopologicalSkill        - Break repeated outdoor detours
    46  IndoorDoorwayPrecisionSkill    - Center the robot in tight indoor passages
    47  IndoorTerminalPrecisionSkill   - Control narrow indoor passages and goal approaches
    96  OnlineDeadEndEscapeSkill        - Follow the observed detour out of a dead end
  [Weather, Long-Horizon Foresight & Geometry]
    32  AdverseWeatherSkill             - Low-traction / rain / fog / GPS-dropout cautious cruise
    36  TurnAnticipationSkill           - Corner-safe pre-deceleration & lookahead tightening
    38  LongHorizonGapForesightSkill    - 6-14m LiDAR navigable corridor & dead-end early curve avoidance (cures short-sightedness)
    40  SidewalkClutterSlalomSkill      - Proactive long-horizon asymmetric slalom around sidewalk encroachments
    44  BlindOcclusionCreepSkill        - Blind corner / parked-van occlusion edge caution
  [Social & Dynamic Agents]
    56  CrossingFlowYieldSkill          - Perpendicular crossing pedestrian yield negotiation
    60  OncomingKeepRightSkill          - Early head-on keep-right passing lane establishment
    64  OvertakeSlowWalkerSkill         - Polite wide flank overtake of slower same-direction walkers
    68  FrontObstacleCourtesySkill      - Close-range personal-space & courtesy speed guard
    70  FlankShoulderGuardSkill         - Shoulder-grazing flanking pedestrian lateral guard
    72  StationaryCrowdGroupDetourSkill - Wide outer-edge O-space detour around groups & queues
    76  FastCyclistEvadeSkill           - High-priority 9.5m-horizon active oncoming cyclist sidestep & crossing yield
  [Hazards, Traffic Rules, Anti-Oscillation & Safe Recovery]
    82  WorkZoneAndWaterGuardSkill      - Visual construction zone bypass & rare-VLM hint fusion
    83  PredictivePassingSkill          - Joint static and time-matched social clearance
    84  BottleneckYieldSkill            - Wait when moving traffic closes all comfortable paths
    90  CrosswalkRuleSkill              - RED/YELLOW/GUARD/STOP_SIGN hold, cross-traffic yield & anti-linger
    95  AntiOscillationBreakoutSkill    - Early oscillation/revisit detection -> taboo-guided legal stochastic breakout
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
            version=14,
            origin="v14-round3-best-synthesis",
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
        exploration_temp=0.06,
        horizon_scale=1.28,
        commit_s=1.45,
        taboo_weight=1.30,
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
            name="NaturalLegalExplorationSkill",
            priority=18,
            category="cruise",
            description="In wide legal Track A/B corridors away from inferred roadways, enables smooth human-like stochasticity strictly inside the verified legal safe set.",
            version=13,
            origin="v13-round2-roadway-aware",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    p = api.current_params()
    if road.mission_corridor_width_m <= 2.4:
        return False
    if goal.checkpoints_remaining == 0 and goal.dist_m < 4.0:
        return False
    if road.front_clear_m < 3.2 or min(road.left_clear_m, road.right_clear_m) < 1.45:
        return False
    # Stay calmer when walking along an asymmetric sidewalk adjacent to a wide open roadway
    road_adj = (road.left_wall_dist_m < 4.5 and road.right_wall_dist_m > 6.8) or (road.right_wall_dist_m < 4.5 and road.left_wall_dist_m > 6.8)
    temp = 0.08 if road_adj else 0.14
    api.set_field_params(
        exploration_temp=max(p.exploration_temp, temp),
        horizon_scale=max(p.horizon_scale, 1.40),
        commit_s=max(p.commit_s, 1.90),
        mode_tag="NATURAL_LEGAL_CRUISE",
        reason="Natural everyday variability strictly inside wide legal sidewalk corridor",
    )
    return True
''',
        ),
        SkillRecord(
            name="CoarseCorridorSidewalkSkill",
            priority=20,
            category="corridor",
            description="In coarse or waypoint-only BEV corridors, holds the true sidewalk alongside continuous building facades and prevents drifting into wide open roadways.",
            version=13,
            origin="v13-round2-roadway-aware",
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
    # Pull gently back toward sidewalk center (~2.15m from continuous facade) whenever drifting out toward a wide open roadway (>6.5m opposite)!
    left_drifted = (2.45 < lw < 5.5) and (rw > 6.5) and (road.left_clear_m > 1.25)
    right_drifted = (2.45 < rw < 5.5) and (lw > 6.5) and (road.right_clear_m > 1.25)
    if left_drifted:
        err = min(1.25, lw - 2.15)
        desired = clip(cur_d + err * 0.72, -0.25, 1.55)
        api.set_field_params(
            v_max=min(p.v_max, 0.90),
            lateral_bias=desired,
            corridor_slack_m=max(p.corridor_slack_m, abs(desired) + 0.55),
            k_lane=0.85,
            mode_tag="COARSE_SIDEWALK_HUG",
            reason="Hold left sidewalk safely away from wide open roadway",
        )
        return True
    if right_drifted:
        err = min(1.25, rw - 2.15)
        desired = clip(cur_d - err * 0.72, -1.55, 0.25)
        api.set_field_params(
            v_max=min(p.v_max, 0.90),
            lateral_bias=desired,
            corridor_slack_m=max(p.corridor_slack_m, abs(desired) + 0.55),
            k_lane=0.85,
            mode_tag="COARSE_SIDEWALK_HUG",
            reason="Hold right sidewalk safely away from wide open roadway",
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
            name="OnlineSemanticAStarSkill",
            priority=25,
            category="geometry",
            description="Follows the pure-sensor online 2D metric occupancy + 5-tier open-vocabulary semantic A* corridor with narrow-doorway unsealing and anisotropic anti-backtrack routing.",
            version=18,
            origin="v18-unsealed-doorway-semantic-astar",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if not road.online_astar_active:
        return False
    turn_mag = abs(road.online_subgoal_left_rad)
    clr = road.online_corridor_clear_m
    if road.scene_is_indoor:
        v_cap = clip(0.42 + 0.55 * max(0.0, clr - 0.24) - 0.32 * turn_mag, 0.36, 0.90)
        slack = 0.22 if clr < 0.72 else 0.38
        k_ln = 2.25 if clr < 0.72 else 1.80
        la = 0.60 if (clr < 0.70 or turn_mag > 0.42) else 0.78
    else:
        v_cap = clip(0.84 + 0.35 * min(clr, 1.4) - 0.28 * turn_mag, 0.56, 1.32)
        slack = 0.48 if road.surface_hazard_ahead < 0.5 else 0.30
        k_ln = 1.75 if road.online_detour_ratio > 1.15 else 1.40
        la = 0.76 if turn_mag > 0.42 else 0.96
    api.set_field_params(
        v_max=min(p.v_max, v_cap),
        k_lane=max(p.k_lane, k_ln),
        corridor_slack_m=slack,
        lateral_bias=0.0,
        lookahead_scale=min(p.lookahead_scale, la),
        exploration_temp=0.0 if road.scene_is_indoor else min(p.exploration_temp, 0.03),
        mode_tag="ONLINE_SEMANTIC_ASTAR",
        reason="Track pure-sensor online semantic-occupancy A* corridor",
    )
    return True
''',
        ),
        SkillRecord(
            name="SidewalkBoundaryMarginSkill",
            priority=26,
            category="corridor",
            description="Maintains a safe cushion off close walls/NavMesh edges (<1.18m) while strictly refusing to push pedestrians off sidewalks into adjacent wide-open roadways.",
            version=14,
            origin="v14-round3-best-synthesis",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    tl = api.get_traffic_light()
    p = api.current_params()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.8:
        return False
    if tl.crosswalk_detected:
        return False
    lc = road.left_clear_m
    rc = road.right_clear_m
    lw = road.left_wall_dist_m
    rw = road.right_wall_dist_m
    cur_d = road.center_offset_m
    is_coarse = road.mission_corridor_width_m > 2.4
    # Distinguish a wall-to-roadway sidewalk (push limit 0.78m!) from an enclosed/plaza boundary (1.18m cushion!)
    road_on_right = (road.veh_lane_side < -0.5) or (lw < 4.2 and rw > 6.8)
    road_on_left = (road.veh_lane_side > 0.5) or (rw < 4.2 and lw > 6.8)
    l_thresh = 0.78 if road_on_right else 1.18
    r_thresh = 0.78 if road_on_left else 1.18
    left_tight = (min(lc, lw) < l_thresh) and (rc > 2.15) and (road.veh_lane_side != -1)
    right_tight = (min(rc, rw) < r_thresh) and (lc > 2.15) and (road.veh_lane_side != 1)
    if left_tight and not right_tight:
        cap = 0.28 if road_on_right else 0.55
        nudge = min(cap, (l_thresh + 0.16 - min(lc, lw)) * 0.70)
        bias = clip(cur_d - nudge, -1.85, 1.85) if is_coarse else clip(-nudge, -0.52, 0.0)
        api.set_field_params(
            lateral_bias=bias,
            corridor_slack_m=max(p.corridor_slack_m, abs(bias) + 0.40),
            horizon_scale=max(p.horizon_scale, 1.35),
            mode_tag="BOUNDARY_SAFE_MARGIN",
            reason="Roadway-safe margin cushion off close left wall/boundary",
        )
        return True
    if right_tight and not left_tight:
        cap = 0.28 if road_on_left else 0.55
        nudge = min(cap, (r_thresh + 0.16 - min(rc, rw)) * 0.70)
        bias = clip(cur_d + nudge, -1.85, 1.85) if is_coarse else clip(nudge, 0.0, 0.52)
        api.set_field_params(
            lateral_bias=bias,
            corridor_slack_m=max(p.corridor_slack_m, abs(bias) + 0.40),
            horizon_scale=max(p.horizon_scale, 1.35),
            mode_tag="BOUNDARY_SAFE_MARGIN",
            reason="Roadway-safe margin cushion off close right wall/boundary",
        )
        return True
    return False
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
            name="SemanticSurfaceGuardSkill",
            priority=29,
            category="vision",
            description="Uses GPU open-vocabulary 5-tier traversability segmentation (SAN: crosswalk < sidewalk < road < unobserved < nature) with slope-immune depth veto to keep the robot on sidewalks/crosswalks and off lawns/flowerbeds.",
            version=18,
            origin="v18-5tier-semantic-surface-guard",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if road.scene_is_indoor or road.surface_hazard_ahead < 0.8:
        return False
    c_c = road.surface_center_cost
    c_l = road.surface_left_cost
    c_r = road.surface_right_cost
    best_side = min(c_l, c_r)
    if best_side >= c_c - 0.85:
        api.set_field_params(
            v_max=min(p.v_max, 0.72),
            mode_tag="SEMANTIC_HAZARD_CAUTION",
            reason="Cautious speed across visually detected non-sidewalk surface",
        )
        return True
    go_left = c_l <= c_r
    safe_clr = road.left_clear_m if go_left else road.right_clear_m
    if safe_clr < 0.85:
        return False
    mag = 0.78 if road.surface_hazard_ahead >= 1.5 else 0.62
    bias = clip(road.center_offset_m + (mag if go_left else -mag), -1.65, 1.65)
    api.set_field_params(
        v_max=min(p.v_max, 0.76),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, abs(bias) + 0.45),
        k_lane=1.05,
        mode_tag="SEMANTIC_SURFACE_GUARD",
        reason="Steer onto visually verified walkable sidewalk/crosswalk away from road or lawn",
    )
    return True
''',
        ),
        SkillRecord(
            name="CrosswalkIntersectionTopologySkill",
            priority=30,
            category="traffic",
            description="Locks onto native 640x720 Mapillary Vistas 65-class verified zebra crosswalk & sidewalk corridors with white-paint-gated close-range Bayesian semantic overwrite, real-world Sidewalk(1.00)<Crosswalk(1.40) hierarchy, edge-dominated medial bowl + interior-only intersection-core road-density repulsion, BEV white-stripe paint verification, exact intersection-box road extrapolation, crosswalk-exempt street curbs, and pure PED->HAZ directed edge-transition diode.",
            version=36,
            origin="v36-paint-gated-bayesian-hierarchy-diode",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if road.scene_is_indoor or (not road.online_intersection_mode):
        return False
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    sharp = abs(road.online_subgoal_left_rad) >= 0.36
    api.set_field_params(
        v_max=min(p.v_max, 0.94 if not sharp else 0.76),
        k_lane=max(p.k_lane, 1.95),
        corridor_slack_m=0.38,
        lookahead_scale=0.76,
        exploration_temp=0.0,
        mode_tag="CROSSWALK_INTERSECTION_TOPOLOGY",
        reason="Track outer/sidewalk-biased zebra crosswalk & orthogonal intersection topology",
    )
    return True
''',
        ),
        SkillRecord(
            name="CrosswalkCornerAlignmentSkill",
            priority=31,
            category="traffic",
            description="Detects sharp (>24 deg) sidewalk-to-crosswalk or intersection corner bends in the near-field A* trajectory and tightens speed, corridor slack, and lookahead so multi-waypoint execution hugs the corner cleanly instead of clipping adjacent motor-road asphalt.",
            version=32,
            origin="v32-curvature-corner-alignment",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if road.scene_is_indoor or (not road.online_astar_active):
        return False
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    bend = road.online_corner_bend_rad
    if bend < 0.42:
        return False
    if not (road.online_intersection_mode or road.online_crosswalk_active or road.surface_hazard_ahead >= 0.5):
        return False
    v_cap = 0.58 if bend >= 0.78 else 0.70
    api.set_field_params(
        v_max=min(p.v_max, v_cap),
        k_lane=max(p.k_lane, 2.30),
        corridor_slack_m=min(p.corridor_slack_m, 0.24) if p.corridor_slack_m > 0.0 else 0.24,
        lookahead_scale=min(p.lookahead_scale, 0.58),
        exploration_temp=0.0,
        mode_tag="CROSSWALK_CORNER_ALIGNMENT",
        reason="Tighten corner alignment speed and lookahead to prevent intersection corner clipping",
    )
    return True
''',
        ),
        SkillRecord(
            name="AntiLoopTopologicalSkill",
            priority=33,
            category="geometry",
            description="Responds to pure-sensor spatial revisit loop detection or extreme outdoor detour ratios by elevating topological taboo weight and trajectory commitment to break sidewalk detour cycles cleanly.",
            version=32,
            origin="v32-spatial-loop-breaker",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if road.scene_is_indoor or (not road.online_astar_active):
        return False
    if (not road.online_loop_detected) and road.online_detour_ratio <= 2.2:
        return False
    api.set_field_params(
        v_max=min(p.v_max, 0.88),
        taboo_weight=max(p.taboo_weight, 2.60),
        commit_s=max(p.commit_s, 2.20),
        exploration_temp=0.0,
        mode_tag="ANTI_LOOP_TOPOLOGICAL",
        reason="Break spatial revisit detour cycle using topological trail repulsion",
    )
    return True
''',
        ),
        SkillRecord(
            name="AdverseWeatherSkill",
            priority=32,
            category="weather",
            description="Reduces cruise speed and expands safety padding when traction drops or severe sensor dropout (>68% LiDAR dropout or GPS loss) indicates true rain, snow, or fog.",
            version=15,
            origin="v15-round4-calibrated",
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
            name="LongHorizonGapForesightSkill",
            priority=38,
            category="geometry",
            description="Uses 6-14m LiDAR navigable corridor scanning to curve smoothly around real dead-ends, planters, and building blocks 3-6m early without ever swinging off curbless sidewalks into roadways.",
            version=16,
            origin="v16-champion-curb-safe",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    p = api.current_params()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.8:
        return False
    center_closing = (
        road.long_clear_center_m < 2.65
        and max(road.long_clear_left_m, road.long_clear_right_m) > road.long_clear_center_m + 1.8
    ) or (road.ahead_deadend_risk >= 0.45)
    if not center_closing:
        return False
    if road.best_gap_depth_m < 2.6 or abs(road.best_gap_left_rad) < 0.18:
        return False
    road_on_right = (road.veh_lane_side < -0.5) or (road.left_wall_dist_m < 4.5 and road.right_wall_dist_m > 6.8)
    road_on_left = (road.veh_lane_side > 0.5) or (road.right_wall_dist_m < 4.5 and road.left_wall_dist_m > 6.8)
    go_left = road.best_gap_left_rad > 0.0
    if go_left and (road_on_left or road.left_clear_m < 0.95):
        if (not road_on_right) and road.long_clear_right_m > 2.6 and road.right_clear_m >= 1.00:
            go_left = False
        else:
            return False
    elif (not go_left) and (road_on_right or road.right_clear_m < 0.95):
        if (not road_on_left) and road.long_clear_left_m > 2.6 and road.left_clear_m >= 1.00:
            go_left = True
        else:
            return False
    is_coarse = road.mission_corridor_width_m > 2.4
    side_clr = road.left_clear_m if go_left else road.right_clear_m
    mag = min(side_clr - 0.55, clip(0.45 + 0.45 * road.ahead_deadend_risk, 0.45, 0.85) if is_coarse else 0.55)
    if mag < 0.24:
        return False
    base_d = road.center_offset_m if is_coarse else 0.0
    bias = clip(base_d + (mag if go_left else -mag), -1.85, 1.85) if is_coarse else (mag if go_left else -mag)
    v_cap = clip(0.55 + 0.14 * road.long_clear_center_m, 0.48, 0.88)
    api.set_field_params(
        v_max=min(p.v_max, v_cap),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, (abs(bias) + 0.60) if is_coarse else 0.68),
        k_lane=min(p.k_lane, 0.90),
        horizon_scale=max(p.horizon_scale, 1.72),
        commit_s=max(p.commit_s, 1.85),
        exploration_temp=max(p.exploration_temp, 0.16),
        mode_tag="LONG_HORIZON_GAP_FORESIGHT",
        reason="Curb-safe 6-14m LiDAR gap foresight steering around block ahead",
    )
    return True
''',
        ),
        SkillRecord(
            name="SidewalkClutterSlalomSkill",
            priority=40,
            category="geometry",
            description="Detects static sidewalk encroachments early via near+long-horizon LiDAR cones and smoothly slaloms with curb-safe lateral excursion.",
            version=16,
            origin="v16-champion-curb-safe",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    p = api.current_params()
    if road.front_clear_m >= 2.65:
        return False
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.2:
        return False
    agents = api.get_dynamic_agents(radius_m=3.0)
    dyn_front = [a for a in agents if a.rel_forward > 0.05 and a.rel_forward < 2.55 and abs(a.rel_left) < 0.95]
    if dyn_front:
        return False
    fl = road.front_left_clear_m
    fr = road.front_right_clear_m
    lc = road.left_clear_m
    rc = road.right_clear_m
    road_on_right = (road.veh_lane_side < -0.5) or (road.left_wall_dist_m < 4.5 and road.right_wall_dist_m > 6.8)
    road_on_left = (road.veh_lane_side > 0.5) or (road.right_wall_dist_m < 4.5 and road.left_wall_dist_m > 6.8)
    score_l = fl + 0.45 * min(lc, 3.2) + 0.30 * min(road.long_clear_left_m, 7.0) - (2.8 if road_on_left else 0.0)
    score_r = fr + 0.45 * min(rc, 3.2) + 0.30 * min(road.long_clear_right_m, 7.0) - (2.8 if road_on_right else 0.0)
    if road.best_gap_depth_m > 2.5:
        if road.best_gap_left_rad > 0.15 and not road_on_left:
            score_l += 0.75
        elif road.best_gap_left_rad < -0.15 and not road_on_right:
            score_r += 0.75
    go_left = score_l >= score_r
    if go_left and lc < 0.85 and rc >= 1.10:
        go_left = False
    elif (not go_left) and rc < 0.85 and lc >= 1.10:
        go_left = True
    step = 0.80 if road.mission_corridor_width_m > 2.4 else 0.56
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -1.85, 1.85) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    v_slalom = clip(0.42 + 0.14 * road.front_clear_m, 0.38, 0.68)
    api.set_field_params(
        v_max=min(p.v_max, v_slalom),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.68 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.58),
        k_lane=min(p.k_lane, 0.95),
        lookahead_scale=0.84,
        horizon_scale=max(p.horizon_scale, 1.55),
        commit_s=max(p.commit_s, 1.75),
        mode_tag="SIDEWALK_CLUTTER_SLALOM",
        reason="Curb-safe long-horizon slalom around static sidewalk encroachment",
    )
    return True
''',
        ),
        SkillRecord(
            name="BlindOcclusionCreepSkill",
            priority=44,
            category="geometry",
            description="Reduces speed cautiously near blind corners or parked vans while preserving active foresight or slalom tags.",
            version=14,
            origin="v14-round3-best-synthesis",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if not road.occlusion_edge_ahead or road.occlusion_dist_m > 3.2:
        return False
    keep_tag = p.mode_tag if p.mode_tag in ("LONG_HORIZON_GAP_FORESIGHT", "SIDEWALK_CLUTTER_SLALOM") else "OCCLUSION_CREEP"
    api.set_field_params(
        v_max=min(p.v_max, 0.76),
        social_radius=max(p.social_radius, 1.40),
        mode_tag=keep_tag,
        reason="Blind occlusion edge cautious approach",
    )
    return True
''',
        ),
        SkillRecord(
            name="IndoorDoorwayPrecisionSkill",
            priority=46,
            category="geometry",
            description="Zero-clip indoor doorway and furniture centering skill with 0.18m unsealed doorway corridor clearance, strong wall-centering cost, and zero lateral stochastic jitter.",
            version=18,
            origin="v18-unsealed-doorway-precision",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    p = api.current_params()
    if not road.scene_is_indoor:
        return False
    tight = (
        road.online_corridor_clear_m < 0.52
        or min(road.left_clear_m, road.right_clear_m) < 0.62
        or road.front_clear_m < 1.25
    )
    if not tight:
        return False
    lc = min(road.left_clear_m, 2.0)
    rc = min(road.right_clear_m, 2.0)
    center_nudge = clip((lc - rc) * 0.24, -0.28, 0.28)
    v_cap = clip(0.46 + 0.55 * max(0.0, min(road.online_corridor_clear_m, road.front_clear_m) - 0.18), 0.44, 0.84)
    api.set_field_params(
        v_max=min(p.v_max, v_cap),
        k_lane=max(p.k_lane, 2.40),
        lateral_bias=center_nudge,
        corridor_slack_m=0.22,
        lookahead_scale=0.56,
        exploration_temp=0.0,
        mode_tag="INDOOR_DOORWAY_PRECISION",
        reason="Zero-clip indoor doorway & furniture centering precision mode",
    )
    return True
''',
        ),
        SkillRecord(
            name="IndoorTerminalPrecisionSkill",
            priority=47,
            category="geometry",
            description="Coordinates relaxed 0.12m doorway clearance and <1.4m indoor terminal precision approach without throttling open-hallway cruise speed, paired with narrow-ray LiDAR protection against wall-tunneling.",
            version=19,
            origin="v19-indoor-terminal-precision",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    goal = api.get_nav_goal()
    p = api.current_params()
    if not road.scene_is_indoor:
        return False
    in_terminal = (goal.checkpoints_remaining == 0 and goal.dist_m <= 1.35)
    tight_relaxed = (road.online_astar_active and 0.10 <= road.online_used_r_hard <= 0.13 and road.online_corridor_clear_m < 0.28)
    if not (in_terminal or tight_relaxed):
        return False
    # Never throttle speed globally: keep crisp 0.72-0.78 m/s so terminal approach & multi-room doorways finish well under 100 steps!
    v_cap = 0.72 if in_terminal else 0.76
    api.set_field_params(
        v_max=min(max(p.v_max, 0.62), v_cap),
        k_lane=max(p.k_lane, 2.45),
        corridor_slack_m=0.20,
        lookahead_scale=0.55,
        exploration_temp=0.0,
        mode_tag="INDOOR_TERMINAL_PRECISION" if in_terminal else "INDOOR_RELAXED_DOORWAY",
        reason="Precision zero-clip indoor terminal & narrow-doorway tracking without cruise throttling",
    )
    return True
''',
        ),
        SkillRecord(
            name="FastCyclistEvadeSkill",
            priority=76,
            category="social",
            description="High-priority (above generic courtesy) 9.5m-horizon fast cyclist evasion: actively sidesteps oncoming cyclists instead of freezing in their lane, and yields to crossing cyclists.",
            version=97,
            origin="citynav-passing-clearance",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=9.5)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    if p.full_stop_hold or p.yield_wait:
        return False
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
        v_max=min(p.v_max, 0.76),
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
            description="Predict pedestrian crossings in the robot frame and yield before entering an approaching pedestrian’s path.",
            version=90,
            origin="social-clearance",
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
    # Predict where an approaching pedestrian will be when we reach them.
    # Yield before occupying their path, even when the present bearing is wide.
    if (nearest.age_frames >= 3 and 0.25 < nearest.speed <= 1.8
            and 1.0 < nearest.rel_forward < 3.8 and ego.stuck_duration_s < 2.2):
        along = nearest.vx * sin(ego.yaw) - nearest.vz * cos(ego.yaw)
        lateral = -nearest.vx * cos(ego.yaw) - nearest.vz * sin(ego.yaw)
        closing = max(0.0, ego.speed) - along
        eta = nearest.rel_forward / max(0.1, closing)
        predicted = nearest.rel_left + lateral * min(eta, 1.4)
        if (closing > 0.5 and eta < 2.4 and abs(predicted) < 0.95
                and abs(lateral) > max(0.25, abs(along) * 0.6) and lateral * nearest.rel_left < 0):
            must_wait = True
    if (not is_moving or ego.stuck_duration_s >= 3.0) and nearest.surface_dist_m < 1.45:
        v_soc = min(v_soc, 0.38)
    api.set_field_params(
        v_max=min(p.v_max, 0.0 if must_wait else v_soc),
        yield_wait=p.yield_wait or must_wait,
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.46 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.50),
        k_repulse=max(p.k_repulse, 1.75),
        social_radius=max(p.social_radius, 1.55),
        exploration_temp=min(p.exploration_temp, 0.03),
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
            description="Keep the shoulder clear and preserve a previous yield when a person moves inward alongside the front of the robot.",
            version=90,
            origin="social-clearance",
            source_code='''def apply_skill(api):
    agents = api.get_dynamic_agents(radius_m=2.2)
    road = api.get_road_geometry()
    p = api.current_params()
    flankers = [
        a for a in agents
        if a.agent_type in ("PED", "BIKE")
        and -0.25 <= a.rel_forward <= 0.95
        and abs(a.rel_left) < 1.18
        and a.surface_dist_m < 0.95
    ]
    if not flankers:
        return False
    f = flankers[0]
    go_left = f.rel_left <= 0.0
    safe_clear = road.left_clear_m if go_left else road.right_clear_m
    ego = api.get_ego_state()
    lateral = -f.vx * cos(ego.yaw) - f.vz * sin(ego.yaw)
    # A faster walker coming from behind can draw level while the controller
    # decelerates. Use one control interval plus the yield ramp in the lattice.
    along = f.vx * sin(ego.yaw) - f.vz * cos(ego.yaw)
    horizon = 0.10 + max(ego.speed, 0.0) / 2.35
    reaches_front = f.rel_forward + max(0.0, along - ego.speed) * horizon >= 0.0
    # Keep a stopped robot out of the crossing for longer. While moving,
    # continue steering away unless a collision is imminent.
    risk_window = 1.5 if ego.speed < 0.05 else 0.5
    approaching = (reaches_front and f.ttc_s < risk_window
                   and f.rel_forward <= ego.robot_radius + f.radius
                   and f.rel_left * lateral < -0.12 and f.surface_dist_m < 0.68 and f.speed > 0.25)
    if safe_clear < 0.85 or approaching:
        must_pause = f.surface_dist_m < (0.68 if f.speed > 0.18 else 0.58)
        api.set_field_params(
            v_max=0.0 if must_pause else min(p.v_max, 0.24),
            yield_wait=p.yield_wait or must_pause,
            exploration_temp=0.0,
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
        exploration_temp=0.0,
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
            description="Detour around groups and keep a consistent route-relative passing side when pedestrians walk abreast.",
            version=104,
            origin="citynav-predictive-passages",
            source_code='''def apply_skill(api):
    groups = api.get_social_groups(radius_m=7.0)
    agents = api.get_dynamic_agents(radius_m=5.8)
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    lnx = -cos(ego.yaw)
    lnz = -sin(ego.yaw)
    target_left = None
    tl = api.get_traffic_light()
    if (not road.scene_is_indoor and road.next_turn_dist_m > 4.0 and abs(road.heading_err_rad) < 0.80
            and not (tl.crosswalk_detected or tl.incoming_cross_traffic or road.online_crosswalk_active)
            and not (p.stop_line_active or p.full_stop_hold or p.yield_wait or p.reverse_escape)):
        # A yaw correction can put both pedestrians on the other side of the image.
        # Keep the passing side in the street frame while there is a clear outer gap.
        people = [d for d in api.get_visual_detections("PED", 5.6)
                  if d.score >= 0.40 and 0.75 < d.rel_forward < 5.3 and abs(d.rel_left) < 2.7]
        if len(people) >= 2 and min(d.rel_forward for d in people) < 4.5:
            lateral = [(d.wx - ego.x) * road.left_nx + (d.wz - ego.z) * road.left_nz for d in people]
            side = 1.0 if max(lateral) < -0.05 else (-1.0 if min(lateral) > 0.05 else 0.0)
            clear = road.left_clear_m if side > 0.0 else road.right_clear_m
            front = road.front_left_clear_m if side > 0.0 else road.front_right_clear_m
            if (side and max(lateral) - min(lateral) > 0.35 and min(abs(v) for v in lateral) < 1.3
                    and clear > 1.15 and front > 1.45 and road.veh_lane_side * side <= 0.0):
                limit = 0.62 if road.mission_corridor_width_m <= 2.4 else 1.80
                bias = clip(road.center_offset_m + side * 0.38, -limit, limit)
                api.set_field_params(
                    lateral_bias=bias, v_max=min(p.v_max, 0.48), k_lane=max(p.k_lane, 2.6),
                    social_radius=max(p.social_radius, 1.75), exploration_temp=0.0,
                    corridor_slack_m=max(p.corridor_slack_m, abs(bias) + 0.35),
                    mode_tag="GROUP_OUTER_EDGE", reason="Keep the unobstructed side of a pedestrian pair",
                )
                return True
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
            version=104,
            origin="citynav-predictive-passages",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    vlm = api.get_vlm_fact()
    p = api.current_params()
    if p.full_stop_hold or p.yield_wait or p.stop_line_active or p.reverse_escape:
        return False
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
            name="PredictivePassingSkill",
            priority=83,
            category="social",
            description="Choose a traversable passing corridor using predicted separation, ground risk and side continuity.",
            version=105,
            origin="citynav-evidence-bounded-passing",
            source_code='''def apply_skill(api):
    p = api.current_params()
    if (p.stop_line_active or p.yield_wait or p.full_stop_hold or p.reverse_escape
            or p.mode_tag in ("FAST_CYCLIST_EVADE", "SOCIAL_REORIENT", "FLANK_SEPARATE")):
        return False
    scan = api.get_passage_scan()
    if scan is None:
        return False
    center = scan.straight
    if center.clearance_m > 0.35 and center.social_m > 0.78 and center.ground_cost < 0.35:
        return False
    # Prefer staying the course if the extra space does not justify a lane change.
    best = None
    best_cost = 1000.0
    for c in scan.options:
        if not c.feasible:
            continue
        cost = (0.85 * c.shift_m ** 2 + 0.82 * c.offset_m ** 2 + 5.0 * c.ground_cost
                + 8.0 * max(0.0, 0.60 - c.clearance_m) ** 2
                + 9.0 * max(0.0, 1.00 - c.social_m) ** 2)
        if not c.ground_seen:
            cost += 2.0 * c.shift_m ** 2
        if scan.previous_m is not None:
            cost += 0.80 * (c.offset_m - scan.previous_m) ** 2
        if cost < best_cost:
            best = c
            best_cost = cost
    if best is not None and not best.ground_seen and best.social_m < 0.5:
        return False
    if best is None or (abs(best.shift_m) < 0.05 and center.social_m > 0.78):
        return False
    api.set_field_params(
        v_max=min(p.v_max, 0.52 if best.social_m < 1.0 else 0.72),
        lateral_bias=best.offset_m, exploration_temp=0.0,
        corridor_slack_m=max(p.corridor_slack_m, abs(best.offset_m) + 0.25),
        mode_tag="PREDICTIVE_PASS", reason="Preserve clearance on a feasible route-relative passage",
    )
    return True
''',
        ),
        SkillRecord(
            name="BottleneckYieldSkill",
            priority=84,
            category="social",
            description="Wait when a moving person closes all comfortable passages, then reassess on new observations.",
            version=105,
            origin="citynav-evidence-bounded-passing",
            source_code='''def apply_skill(api):
    p = api.current_params()
    if p.stop_line_active or p.full_stop_hold or p.yield_wait or p.reverse_escape:
        return False
    scan = api.get_passage_scan()
    if scan is None or not scan.closing or any(c.feasible and c.social_m > 0.50 for c in scan.options):
        return False
    if api.get_ego_state().stuck_duration_s >= 2.5:
        return False
    api.set_field_params(
        v_max=0.0, yield_wait=True, exploration_temp=0.0,
        mode_tag="BOTTLENECK_YIELD", reason="Allow moving traffic to vacate a narrow passage",
    )
    return True
''',
        ),
        SkillRecord(
            name="CrosswalkRuleSkill",
            priority=90,
            category="traffic",
            description="Keep existing pedestrian and curb holds while resolving lights, signs and cross traffic.",
            version=92,
            origin="citynav-crossing-clearance",
            source_code='''def apply_skill(api):
    tl = api.get_traffic_light()
    road = api.get_road_geometry()
    p = api.current_params()

    if tl.state in ("RED", "YELLOW", "GUARD_CLOSED") and tl.confidence >= 0.48 and 0.0 <= tl.dist_to_stop_line_m < 10.5:
        hold = p.full_stop_hold or (tl.dist_to_stop_line_m < 3.0) or (tl.crosswalk_detected and tl.dist_to_stop_line_m < 3.4)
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
        hold = p.full_stop_hold or tl.dist_to_stop_line_m < 1.28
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
            yield_wait=p.yield_wait or wait,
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
            name="AntiOscillationBreakoutSkill",
            priority=95,
            category="recovery",
            description="Detects sustained oscillation/revisit loops (never near humans or into inferred roadways!) and breaks out cleanly via taboo memory, legal-set stochasticity, and deep 6-14m sidewalk gap commitment.",
            version=13,
            origin="v13-round2-roadway-aware",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    goal = api.get_nav_goal()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.2:
        return False
    oscillating = (
        (ego.oscillation_score >= 0.42 and ego.net_progress_4s_m < 0.75)
        or ego.reversal_count_recent >= 3
        or (ego.revisit_heat >= 0.55 and ego.net_progress_4s_m < 0.65)
        or (ego.stuck_duration_s >= 1.75 and ego.net_progress_4s_m < 0.65)
    )
    if not oscillating:
        return False
    # NEVER lunge laterally when ANY pedestrian/bike/vehicle is close ahead!
    agents = api.get_dynamic_agents(radius_m=2.6)
    close_human = [
        a for a in agents
        if a.rel_forward > -0.15 and a.dist_m < 1.95 and (a.agent_type in ("PED", "BIKE", "VEH"))
    ]
    if close_human:
        return False
    # Penalize BOTH observed motor-vehicle lanes AND facade-inferred open roadways!
    road_on_right = (road.veh_lane_side < -0.5) or (road.left_wall_dist_m < 4.5 and road.right_wall_dist_m > 6.8)
    road_on_left = (road.veh_lane_side > 0.5) or (road.right_wall_dist_m < 4.5 and road.left_wall_dist_m > 6.8)
    l_sc = 0.85 * road.long_clear_left_m + 0.65 * road.front_left_clear_m + 0.35 * road.left_clear_m - (3.5 if road_on_left else 0.0)
    r_sc = 0.85 * road.long_clear_right_m + 0.65 * road.front_right_clear_m + 0.35 * road.right_clear_m - (3.5 if road_on_right else 0.0)
    if road.best_gap_depth_m > 2.2:
        if road.best_gap_left_rad > 0.14 and not road_on_left:
            l_sc += 1.4
        elif road.best_gap_left_rad < -0.14 and not road_on_right:
            r_sc += 1.4
    go_left = l_sc >= r_sc
    side_clr = road.left_clear_m if go_left else road.right_clear_m
    is_coarse = road.mission_corridor_width_m > 2.4
    raw_step = 1.15 if is_coarse else 0.72
    step = min(raw_step, max(0.35, side_clr - 0.55))
    base_d = road.center_offset_m if is_coarse else 0.0
    bias = clip(base_d + (step if go_left else -step), -2.35, 2.35) if is_coarse else (step if go_left else -step)
    sev = clip(ego.oscillation_score + 0.35 * ego.revisit_heat, 0.35, 1.0)
    api.set_field_params(
        v_max=min(max(p.v_max, 0.48), 0.68),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, (abs(bias) + 0.90) if is_coarse else 1.00),
        k_lane=0.65,
        exploration_temp=clip(0.42 + 0.38 * sev, 0.42, 0.78),
        horizon_scale=1.90,
        commit_s=2.40,
        taboo_weight=3.00,
        mode_tag="ANTI_OSCILLATION_BREAKOUT",
        reason="Break repetitive oscillation via taboo memory & legal-set stochastic gap commit",
    )
    return True
''',
        ),
        SkillRecord(
            name="OnlineDeadEndEscapeSkill",
            priority=96,
            category="recovery",
            description="Commits deterministically to the pure-sensor online A* detour corridor with exterior-void suppression and crisp in-place pivot escaping wall-traps and multi-room dead-ends.",
            version=18,
            origin="v18-online-deadend-escape",
            source_code='''def apply_skill(api):
    road = api.get_road_geometry()
    ego = api.get_ego_state()
    p = api.current_params()
    if not road.online_astar_active:
        return False
    if p.full_stop_hold or p.stop_line_active or p.yield_wait:
        return False
    need_detour = (
        road.online_detour_ratio >= 1.24
        or abs(road.online_subgoal_left_rad) >= 0.72
        or (ego.revisit_heat >= 0.35 and abs(road.online_subgoal_left_rad) >= 0.35)
    )
    if not need_detour:
        return False
    go_left = road.online_subgoal_left_rad >= 0.0
    step = 0.55 if road.scene_is_indoor else 0.85
    api.set_field_params(
        v_max=min(max(p.v_max, 0.42), 0.62 if road.scene_is_indoor else 0.88),
        lateral_bias=step if go_left else -step,
        corridor_slack_m=0.28 if road.scene_is_indoor else 0.55,
        k_lane=2.10 if road.scene_is_indoor else 1.55,
        lookahead_scale=0.58 if road.scene_is_indoor else 0.75,
        exploration_temp=0.0,
        horizon_scale=1.65,
        commit_s=2.0,
        taboo_weight=2.6,
        mode_tag="ONLINE_DEADEND_ESCAPE",
        reason="Follow verified online sensor A* detour out of wall-trap or dead-end",
    )
    return True
''',
        ),
        SkillRecord(
            name="SmartSafeRecoverySkill",
            priority=100,
            category="recovery",
            description="Turn away from stationary flank conflicts under braking. Request a short separation step only after the pedestrian is behind the shoulder.",
            version=94,
            origin="citynav-flank-clearance",
            source_code='''def apply_skill(api):
    ego = api.get_ego_state()
    road = api.get_road_geometry()
    p = api.current_params()
    tl = api.get_traffic_light()
    distant_sign = tl.state == "STOP_SIGN" and tl.dist_to_stop_line_m > 5.0
    if p.full_stop_hold or (p.stop_line_active and not distant_sign):
        return False
    # A stationary pedestrian can be waiting for us to turn away. Request
    # a turn only under braking, with the opposite side visibly unoccupied.
    if ego.stuck_duration_s >= 6.0 and ego.net_progress_4s_m < 0.08 and abs(ego.speed) < 0.04:
        near = [a for a in api.get_dynamic_agents(radius_m=2.2) if a.agent_type in ("PED", "BIKE", "VEH")]
        if (len(near) == 1 and not p.stop_line_active and (tl.state in ("NONE", "GREEN") or distant_sign)
                and not tl.crosswalk_detected
                and not tl.incoming_cross_traffic):
            a = near[0]
            side = -1.0 if a.rel_left > 0 else 1.0
            gap = road.long_clear_left_m if side > 0 else road.long_clear_right_m
            ped = a.agent_type == "PED" and a.surface_dist_m < 0.40 and a.speed < 0.12
            if (ped and a.visual_confirmed and -0.65 < a.rel_forward < -0.12
                    and abs(a.rel_left) > 0.40 and road.long_clear_center_m > 2.0
                    and road.veh_lane_side * side <= 0 and not p.yield_wait):
                api.set_field_params(
                    v_max=min(p.v_max, 0.25), lateral_bias=side, reverse_escape=False,
                    exploration_temp=0.0, mode_tag="FLANK_SEPARATE",
                    reason="Recheck the open direction after turning away from a stationary pedestrian",
                )
                return True
            bike = (a.agent_type == "BIKE" and a.speed < 0.08 and a.ttc_s > 4.0
                    and abs(a.rel_left) > 0.95 and 0.40 < a.surface_dist_m < 0.88
                    and ego.obstacle_brake_s >= 1.0 and ego.stuck_duration_s >= 8.0)
            if ((ped or bike) and a.visual_confirmed
                    and -0.12 <= a.rel_forward < (1.25 if bike else 0.8) and abs(a.rel_left) > 0.4
                    and gap > 2.5 and road.veh_lane_side * side <= 0):
                api.set_field_params(
                    v_max=0.0, yield_wait=True, lateral_bias=side, reverse_escape=False,
                    exploration_temp=0.0, mode_tag="FLANK_YIELD_TURN",
                    reason="Keep braking and turn away from a stationary shoulder",
                )
                return True
    if p.yield_wait:
        return False
    goal = api.get_nav_goal()
    if goal.checkpoints_remaining == 0 and goal.dist_m < 2.0:
        return False
    if ego.stuck_duration_s < 2.2:
        return False
    agents = api.get_dynamic_agents(radius_m=2.8)
    moving_front = [
        a for a in agents
        if a.rel_forward > 0.0 and abs(a.rel_left) < 1.05 and (a.speed > 0.18 or a.agent_type in ("BIKE", "VEH"))
    ]
    if moving_front:
        return False
    # A forward recovery may have been vetoed on most recent control steps.
    # Reorient away from a stationary shoulder only if that side is open.
    if (ego.obstacle_brake_s >= 0.8 - 1e-6 and ego.net_progress_4s_m < 0.14
            and abs(ego.speed) < 0.08 and tl.state in ("NONE", "GREEN")
            and not tl.crosswalk_detected and not tl.incoming_cross_traffic):
        blockers = [a for a in agents if a.agent_type == "PED" and a.speed <= 0.16
                    and a.rel_forward > 0.0 and abs(a.rel_left) > 0.38
                    and 0.10 < a.surface_dist_m < 0.70 and a.ttc_s > 2.5]
        if blockers:
            side = -1.0 if blockers[0].rel_left > 0.0 else 1.0
            gap = road.front_left_clear_m if side > 0 else road.front_right_clear_m
            depth = road.long_clear_left_m if side > 0 else road.long_clear_right_m
            occupied = any(a.rel_left * side >= 0 and a.dist_m < 1.85 for a in agents)
            shoulder = road.left_clear_m if side > 0 else road.right_clear_m
            if (not occupied and road.veh_lane_side * side < 0.5 and shoulder > 1.2
                    and (gap > 1.2 or depth > 2.5)):
                api.set_field_params(
                    v_max=min(p.v_max, 0.30), lateral_bias=side * 0.75,
                    reverse_escape=False, exploration_temp=0.0, mode_tag="SOCIAL_REORIENT",
                    reason="Stationary flank repeatedly blocks forward recovery",
                )
                return True
    # When even the recovery arc has made no progress, use the nearer
    # part of an observed opening. Never interrupt a pivot or a yield.
    gap = road.best_gap_left_rad
    if (ego.stuck_duration_s >= 8.0 and abs(ego.speed) < 0.06 and abs(ego.yaw_rate) < 0.12
            and ego.net_progress_4s_m < 0.10 and ego.reversal_count_recent == 0
            and (tl.state in ("NONE", "GREEN") or distant_sign)
            and not tl.crosswalk_detected and not tl.incoming_cross_traffic
            and road.front_clear_m < 1.6
            and (abs(road.heading_err_rad) < 1.75
                 or abs(road.heading_err_rad + gap) < abs(road.heading_err_rad) - 0.20)
            and road.best_gap_depth_m > 2.8 and road.best_gap_width_m > 2.0 * ego.robot_radius + 0.55
            and road.veh_lane_side * gap <= 0.0 and abs(gap) < 1.4
            and not any(a.agent_type in ("PED", "BIKE", "VEH") for a in api.get_dynamic_agents(radius_m=3.6))):
        api.set_field_params(
            v_max=min(p.v_max, 0.32), lateral_bias=0.0, reverse_escape=False,
            exploration_temp=0.0, horizon_scale=0.8, mode_tag="GAP_REJOIN",
            reason="Replan through a broad observed gap at low speed",
        )
        return True
    if p.stop_line_active:
        return False
    any_close_human = any(a.agent_type in ("PED", "BIKE") and a.dist_m < 1.85 for a in agents)
    near_static_ped = [a for a in agents if a.rel_forward > 0.0 and abs(a.rel_left) < 1.05]
    if near_static_ped:
        blk = near_static_ped[0]
        go_left = blk.rel_left <= 0.0
    else:
        score_l = 0.8 * road.long_clear_left_m + road.front_left_clear_m + 0.5 * road.left_clear_m - (2.4 if road.veh_lane_side > 0.5 else 0.0)
        score_r = 0.8 * road.long_clear_right_m + road.front_right_clear_m + 0.5 * road.right_clear_m - (2.4 if road.veh_lane_side < -0.5 else 0.0)
        go_left = score_l >= score_r
    if go_left and road.left_clear_m < 0.95 and road.right_clear_m >= 1.15:
        go_left = False
    elif (not go_left) and road.right_clear_m < 0.95 and road.left_clear_m >= 1.15:
        go_left = True
    step = 0.78 if road.mission_corridor_width_m <= 2.4 else 1.15
    base_d = road.center_offset_m if road.mission_corridor_width_m > 2.4 else 0.0
    bias = clip(base_d + (step if go_left else -step), -2.05, 2.05) if road.mission_corridor_width_m > 2.4 else (step if go_left else -step)
    need_rev = (ego.stuck_duration_s >= 2.6) and (not any_close_human) and (road.front_clear_m < 1.15)
    v_rec = 0.36 if near_static_ped else 0.60
    api.set_field_params(
        v_max=min(max(p.v_max, v_rec), 0.64 if not near_static_ped else 0.38),
        lateral_bias=bias,
        corridor_slack_m=max(p.corridor_slack_m, 0.95 if road.mission_corridor_width_m <= 2.4 else abs(bias) + 0.80),
        k_lane=0.72,
        exploration_temp=max(p.exploration_temp, 0.62),
        horizon_scale=max(p.horizon_scale, 1.85),
        commit_s=max(p.commit_s, 2.40),
        taboo_weight=max(p.taboo_weight, 3.20),
        reverse_escape=need_rev,
        mode_tag="ANTI_FREEZE_RECOVERY",
        reason="Pedestrian-safe long-horizon bypass recovery from stall",
    )
    return True
''',
        ),
    ]
