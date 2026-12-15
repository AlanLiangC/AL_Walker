"""Strongly typed physical-world data contracts for nav_cap.

Coordinate convention (matching CityNav src/math.mjs):
  - Horizontal plane is XZ (x: East/Right, z: South/Back).
  - yaw = 0 faces -Z; forward(yaw) = [sin(yaw), -cos(yaw)]; right(yaw) = [cos(yaw), sin(yaw)].
  - Left-hand normal of tangent (tx, tz) in XZ:
      Look from above (+Y down onto XZ where +X right, -Z up/forward):
      forward = (0, -1), right = (1, 0), left = (-1, 0).
      So left_normal(tx, tz) = (tz, -tx), right_normal(tx, tz) = (-tz, tx).
      We define signed_d > 0 on the LEFT of the path and signed_d < 0 on the RIGHT
      (matching task/07-coap.md: lateral_bias > 0 left, < 0 right).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Literal
import numpy as np


ROBOT_SPECS: dict[str, dict[str, float]] = {
    "go2": {"radius": 0.46, "speed": 1.85, "reverse": 0.95, "turn": 2.60, "length": 0.80, "width": 0.42, "height": 0.60},
    "b2":  {"radius": 0.60, "speed": 2.35, "reverse": 1.12, "turn": 2.20, "length": 1.04, "width": 0.52, "height": 0.78},
    "g1":  {"radius": 0.34, "speed": 1.65, "reverse": 0.72, "turn": 2.35, "length": 0.42, "width": 0.48, "height": 1.32},
}


@dataclass(slots=True)
class RawSensorBundle:
    """Strictly physical sensor inputs only (zero simulator GT leakage)."""
    sim_time: float
    step_dt: float
    robot_id: str
    episode_id: str
    route: np.ndarray                     # (N, 2) world [x, z]
    checkpoints: np.ndarray               # (M, 2) world [x, z]
    next_checkpoint: int
    # 2D LiDAR (raw geometry only, no class labels)
    lidar_valid: bool
    lidar_ranges: np.ndarray              # (K,) float32 meters
    lidar_angle_min: float                # radians (negative = left, positive = right in sensor frame)
    lidar_angle_step: float               # radians
    lidar_max_range: float                # meters
    lidar_sample_time: float
    lidar_forward_offset: float = 0.368   # mounting offset along robot forward
    # IMU
    imu_valid: bool = False
    imu_ang_vel: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float32))
    imu_spec_force: np.ndarray = field(default_factory=lambda: np.array([0.0, 9.81, 0.0], dtype=np.float32))
    imu_sample_time: float = 0.0
    # GPS / RTK-GNSS localization
    gps_valid: bool = False
    gps_pos: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.float32))
    gps_sample_time: float = 0.0
    gps_exact: bool = False
    gps_heading: float | None = None
    gps_speed: float | None = None
    # Optional camera & depth (when running with rendered backend)
    rgb: np.ndarray | None = None         # (H, W, 3) uint8 RGB
    depth: np.ndarray | None = None       # (H_d, W_d) float32 metric depth
    rgb_fov_deg: float = 86.0
    # Navigation route guidance precision & Fair Evaluation Track metadata (public mission map properties)
    eval_track: str = "track-c"           # "track-a" (Macro Point-Goal) | "track-b" (BEV Map+Inst) | "track-c" (Precise Social)
    guidance_level: str = "precise"       # "waypoint-only" | "coarse" | "precise"
    corridor_width_m: float = 1.8
    macro_waypoints: np.ndarray = field(default_factory=lambda: np.zeros((0, 2), dtype=np.float32))
    guidance_hint: str = ""
    public_map_rgb: np.ndarray | None = None  # (256, 256, 3) uint8 zero-GT static OSM-style BEV map tile (Track B only)
    # Optional pure-sensor online semantic occupancy & A* corridor summary (CoaP v17, zero GT)
    online_astar_active: bool = False
    online_detour_ratio: float = 1.0
    online_subgoal_left_rad: float = 0.0
    online_corridor_clear_m: float = 2.0
    surface_hazard_ahead: float = 0.0
    surface_left_cost: float = 1.0
    surface_center_cost: float = 1.0
    surface_right_cost: float = 1.0
    scene_is_indoor: bool = False
    online_crosswalk_active: bool = False
    online_intersection_mode: bool = False
    online_used_r_hard: float = 0.18
    online_loop_detected: bool = False
    online_corner_bend_rad: float = 0.0


@dataclass(slots=True)
class EgoState:
    x: float
    z: float
    y: float
    yaw: float                            # CityNav yaw (0 => -Z)
    speed: float                          # signed forward speed (m/s)
    yaw_rate: float                       # rad/s
    stuck_duration_s: float = 0.0
    gps_dropout_s: float = 0.0
    lidar_dropout_ratio: float = 0.0      # fraction of max-range/missing rays (weather proxy)
    traction_est: float = 1.0             # online estimated grip/speed-tracking ratio
    pose_confidence: float = 1.0
    robot_radius: float = 0.46
    robot_max_speed: float = 1.85
    robot_max_turn: float = 2.60
    # Pure-sensor anti-oscillation & stagnation telemetry (zero GT)
    oscillation_score: float = 0.0        # [0, 1] recent back-and-forth / yaw-flip / revisit oscillation index
    reversal_count_recent: int = 0        # throttle or sharp-turn sign flips in last 5s
    net_progress_4s_m: float = 4.0        # net straight-line displacement over last 4s (m)
    revisit_heat: float = 0.0             # [0, 1] local revisit density within 0.85m over last 16s
    obstacle_brake_s: float = 0.0         # time with forward requests vetoed over the last 2 s


@dataclass(slots=True)
class RoadGeometry:
    s: float                              # arc length along active route (m)
    total_length: float                   # total arc length (m)
    center_offset_m: float                # signed lateral offset d (+left, -right)
    heading_err_rad: float                # wrapped(tangent_yaw - ego_yaw)
    tangent_x: float
    tangent_z: float
    left_nx: float                        # unit left normal in XZ
    left_nz: float
    curvature_ego: float                  # |kappa(s)| (1/m)
    max_curvature: float                  # max |kappa| within lookahead (1/m)
    next_turn_dist_m: float               # distance to next turn > 20 deg
    next_turn_angle_rad: float            # signed angle (+right, -left in CityNav yaw)
    left_clear_m: float                   # LiDAR-measured free distance to left static boundary
    right_clear_m: float                  # LiDAR-measured free distance to right static boundary
    front_clear_m: float                  # LiDAR-measured free distance directly ahead along route
    corridor_width_m: float               # estimated traversable corridor width
    occlusion_edge_ahead: bool = False    # sharp LiDAR range discontinuity near route ahead
    occlusion_dist_m: float = 99.0
    active_seg_end_x: float = 0.0         # current route segment vertex (prevents corner-cutting!)
    active_seg_end_z: float = 0.0
    active_seg_rem_m: float = 99.0
    eval_track: str = "track-c"           # "track-a" | "track-b" | "track-c"
    guidance_level: str = "precise"       # "precise" | "coarse" | "waypoint-only"
    mission_corridor_width_m: float = 1.8 # coarse BEV corridor width from mission (1.8 / 6.5 / 9.0 m)
    macro_goal_x: float = 0.0             # active legal macro corner waypoint X (Track A / B)
    macro_goal_z: float = 0.0             # active legal macro corner waypoint Z (Track A / B)
    macro_goal_dist_m: float = 99.0       # distance to active legal macro corner waypoint
    macro_wp_index: int = 1
    macro_wp_count: int = 0
    left_wall_dist_m: float = 9.0         # flank LiDAR median distance to left static facade
    right_wall_dist_m: float = 9.0        # flank LiDAR median distance to right static facade
    front_left_clear_m: float = 9.0       # near front-left cone clearance (+6..+44 deg)
    front_right_clear_m: float = 9.0      # near front-right cone clearance (-44..-6 deg)
    veh_lane_ahead_m: float = 99.0        # distance to observed motor-vehicle stream ahead
    veh_lane_side: float = 0.0            # +1 = vehicle lane to left, -1 = to right, 0 = none
    # Long-horizon 6-14m LiDAR navigable corridor & multi-gap foresight (cures short-sightedness!)
    long_clear_left_m: float = 9.0        # eroded navigable depth in front-left sector (+18..+68 deg)
    long_clear_center_m: float = 9.0      # eroded navigable depth in center corridor (-18..+18 deg)
    long_clear_right_m: float = 9.0       # eroded navigable depth in front-right sector (-68..-18 deg)
    best_gap_left_rad: float = 0.0        # bearing (+LEFT, -RIGHT) to deepest goal-aligned open gap
    best_gap_width_m: float = 3.0         # physical opening width of best navigable gap (m)
    best_gap_depth_m: float = 9.0         # navigable depth of best gap (0..14 m)
    ahead_deadend_risk: float = 0.0       # [0, 1] high when straight ahead closes < 4.2m while side corridor is deep
    # Pure-sensor online semantic map & A* corridor telemetry (CoaP v17, zero GT)
    online_astar_active: bool = False
    online_detour_ratio: float = 1.0      # A* path length / straight-line distance (>1.25 = multi-room/intersection detour)
    online_subgoal_left_rad: float = 0.0  # signed bearing (+left, -right) to verified online A* subgoal
    online_corridor_clear_m: float = 2.0  # min EDT clearance along next 1.5m of online A* corridor
    surface_hazard_ahead: float = 0.0     # 0=walkable/unknown, 1=asphalt road, 2=grass/lawn/flowerbed
    surface_left_cost: float = 1.0        # mean semantic traversal cost in front-left wedge
    surface_center_cost: float = 1.0      # mean semantic traversal cost straight ahead
    surface_right_cost: float = 1.0       # mean semantic traversal cost in front-right wedge
    scene_is_indoor: bool = False
    online_crosswalk_active: bool = False  # verified pure-CV+SAN zebra crosswalk corridor active (CoaP v19)
    online_intersection_mode: bool = False # verified multi-lane car intersection zone around zebra crosswalks
    online_used_r_hard: float = 0.18       # active online A* clearance radius (m)
    online_loop_detected: bool = False     # pure-sensor spatial revisit loop detected (>12 steps)
    online_corner_bend_rad: float = 0.0    # max near-field A* corner bend angle in next 3.0m (rad)


@dataclass(slots=True)
class VisualDetection:
    """Open-vocabulary 2D visual detection back-projected to 3D via Metric Depth."""
    label: str                            # raw open-vocab text label (e.g. "person", "traffic cone")
    category: Literal["PED", "BIKE", "VEH", "TRAFFIC_LIGHT", "STOP_SIGN", "WORK_ZONE", "OTHER"]
    score: float                          # detection confidence [0, 1]
    bbox_norm: tuple[float, float, float, float]  # (x1, y1, x2, y2) normalized [0, 1]
    dist_m: float                         # metric depth distance (99.0 if unavailable)
    rel_forward: float                    # robot frame +ahead (m)
    rel_left: float                       # robot frame +left (m)
    wx: float                             # projected world X (m)
    wz: float                             # projected world Z (m)
    radius: float = 0.35                  # estimated 3D physical footprint radius
    light_color: Literal["RED", "YELLOW", "GREEN", "UNKNOWN"] = "UNKNOWN"


@dataclass(slots=True)
class TrackedAgent:
    track_id: int
    x: float                              # world XZ
    z: float
    vx: float                             # world XZ velocity (m/s)
    vz: float
    speed: float
    radius: float                         # estimated footprint radius (m)
    rel_forward: float                    # +ahead of ego (m)
    rel_left: float                       # +left of ego (m)
    dist_m: float                         # center-to-center distance (m)
    surface_dist_m: float                 # edge-to-edge clearance (m)
    ttc_s: float                          # analytical time-to-collision (99.0 if diverging)
    agent_type: Literal["PED", "BIKE", "VEH", "STATIC_TEMP"]
    is_oncoming: bool                     # moving toward robot along route
    is_crossing: bool                     # moving roughly perpendicular to route
    age_frames: int = 1
    visual_confirmed: bool = False        # confirmed by Open-Vocab Vision + 3D Depth!


@dataclass(slots=True)
class SocialGroupHull:
    group_id: int
    cx: float
    cz: float
    ax: float                             # endpoint A
    az: float
    bx: float                             # endpoint B
    bz: float
    vx: float
    vz: float
    radius: float                         # bounding social clearance around capsule
    member_count: int
    dist_m: float


@dataclass(slots=True)
class TrafficLightState:
    state: Literal["RED", "YELLOW", "GREEN", "STOP_SIGN", "GUARD_CLOSED", "YIELD_TRAFFIC", "NONE"]
    dist_to_stop_line_m: float            # estimated distance to crosswalk/stop edge (99.0 if none)
    confidence: float                     # [0, 1]
    crosswalk_detected: bool = False
    work_zone_ahead: bool = False
    incoming_cross_traffic: bool = False
    cross_traffic_gap_s: float = 99.0
    stop_sign_hold_elapsed_s: float = 0.0
    stop_sign_cleared: bool = False
    source: str = "none"                  # "none" | "lidar_flow" | "rgb_cv" | "rare_vlm"
    crosswalk_center_u: float = 0.0       # horizontal centroid of detected zebra stripes [-1 left, +1 right]
    in_crosswalk_s: float = 0.0           # continuous seconds spent inside detected crosswalk stripes
    road_asphalt_side: int = 0            # +1 dark asphalt road on left, -1 on right, 0 balanced/unknown (RGB)


@dataclass(slots=True)
class NavGoal:
    goal_x: float
    goal_z: float
    dist_m: float
    bearing_rad: float                    # wrapped(heading_to_goal - ego_yaw)
    remaining_route_m: float
    checkpoints_remaining: int
    mode: Literal["POINT", "CHECKPOINT", "APPROACH"] = "POINT"


@dataclass(slots=True)
class SemanticFact:
    """Structured rare-VLM perception fact (never motor actions)."""
    timestamp: float
    ttl_s: float
    signal: Literal["RED", "YELLOW", "GREEN", "STOP_SIGN", "GUARD_CLOSED", "YIELD", "NONE"] = "NONE"
    crosswalk_ahead: bool = False
    work_zone_ahead: bool = False
    crowd_pattern: Literal["NONE", "QUEUE", "CHAT_CIRCLE", "ONCOMING_NARROW", "CROSSING_FLOW"] = "NONE"
    suggested_side: Literal["NONE", "LEFT", "RIGHT", "WAIT"] = "NONE"
    confidence: float = 0.0
    rationale: str = ""


@dataclass(slots=True)
class FieldParams:
    """Controlled parameter bus from Code-Only Policy Skills -> Continuous Vector Field."""
    v_max: float = 1.35                   # [0.0, 2.0] m/s
    k_tangent: float = 1.45               # [0.3, 3.0]
    k_lane: float = 1.10                  # [0.0, 3.5]
    k_boundary: float = 1.85              # [0.2, 4.0]
    k_repulse: float = 1.35               # [0.2, 3.5]
    w_vortex: float = 1.35                # [0.0, 3.0]
    social_radius: float = 1.25           # [0.55, 2.8] m
    lateral_bias: float = -0.15           # [-2.6, 2.6] m (+left, -right)
    corridor_slack_m: float = 0.0         # [0.0, 4.8] m extra corridor lateral freedom for coarse BEV corridors
    stop_line_active: bool = False
    stop_line_dist_m: float = 99.0
    full_stop_hold: bool = False
    yield_wait: bool = False
    reverse_escape: bool = False
    lookahead_scale: float = 1.0          # [0.4, 1.6]
    # Long-horizon foresight, temporal commitment & strict-legal-set stochastic exploration
    exploration_temp: float = 0.08        # [0.0, 1.0] Boltzmann temperature over strictly LEGAL trajectories
    horizon_scale: float = 1.25           # [0.8, 2.2] multi-horizon lookahead & arc length multiplier
    commit_s: float = 1.40                # [0.4, 4.0] temporal commitment window for chosen legal branch
    taboo_weight: float = 1.20            # [0.0, 4.0] spatial revisit / dead-end taboo avoidance weight
    active_skill: str = "ManifoldCruiseSkill"
    mode_tag: str = "CRUISE_ON_MANIFOLD"
    reason: str = ""

    def clamp_safe(self, robot_max_speed: float = 1.85) -> "FieldParams":
        self.v_max = float(np.clip(self.v_max, 0.0, min(2.0, robot_max_speed)))
        self.k_tangent = float(np.clip(self.k_tangent, 0.3, 3.0))
        self.k_lane = float(np.clip(self.k_lane, 0.0, 3.5))
        self.k_boundary = float(np.clip(self.k_boundary, 0.2, 4.0))
        self.k_repulse = float(np.clip(self.k_repulse, 0.2, 3.5))
        self.w_vortex = float(np.clip(self.w_vortex, 0.0, 3.0))
        self.social_radius = float(np.clip(self.social_radius, 0.55, 2.8))
        self.lateral_bias = float(np.clip(self.lateral_bias, -2.6, 2.6))
        self.corridor_slack_m = float(np.clip(self.corridor_slack_m, 0.0, 4.8))
        self.lookahead_scale = float(np.clip(self.lookahead_scale, 0.4, 1.6))
        self.exploration_temp = float(np.clip(self.exploration_temp, 0.0, 1.0))
        self.horizon_scale = float(np.clip(self.horizon_scale, 0.8, 2.2))
        self.commit_s = float(np.clip(self.commit_s, 0.4, 4.0))
        self.taboo_weight = float(np.clip(self.taboo_weight, 0.0, 4.0))
        self.stop_line_dist_m = float(np.clip(self.stop_line_dist_m, -2.0, 99.0))
        return self


@dataclass(slots=True)
class ActionCommand:
    throttle: float                       # [-1, 1]
    turn: float                           # [-1, 1]
    brake: bool
    shield_triggered: bool = False
    shield_reason: str = ""

    def to_array(self) -> np.ndarray:
        return np.array(
            [
                float(np.clip(self.throttle, -1.0, 1.0)),
                float(np.clip(self.turn, -1.0, 1.0)),
                1.0 if self.brake else 0.0,
            ],
            dtype=np.float32,
        )


@dataclass(slots=True)
class GroundRiskMap:
    """Ground costs in the camera capture frame, indexed by forward then right."""

    costs: np.ndarray
    x: float
    z: float
    yaw: float
    resolution_m: float
    left_edge_m: float

    def sample(self, x: np.ndarray, z: np.ndarray) -> np.ndarray:
        sine, cosine = math.sin(self.yaw), math.cos(self.yaw)
        dx, dz = x - self.x, z - self.z
        rows = np.floor((dx * sine - dz * cosine) / self.resolution_m).astype(int)
        cols = np.floor((dx * cosine + dz * sine - self.left_edge_m) / self.resolution_m).astype(int)
        height, width = self.costs.shape
        valid = (rows >= 0) & (rows < height) & (cols >= 0) & (cols < width)
        sampled = np.zeros_like(x, dtype=np.float32)
        sampled[valid] = self.costs[rows[valid], cols[valid]]
        return sampled


@dataclass
class WorldState:
    """Unified physical-world state reconstructed strictly from raw sensors."""
    sim_time: float
    step_dt: float
    ego: EgoState
    road: RoadGeometry
    traffic: TrafficLightState
    goal: NavGoal
    agents: list[TrackedAgent] = field(default_factory=list)
    groups: list[SocialGroupHull] = field(default_factory=list)
    # Local static SDF grid & manifold handle for fast vector-field queries
    manifold_samples: np.ndarray | None = None     # (S, 8): x, z, tx, tz, lnx, lnz, s, kappa
    sdf_grid: np.ndarray | None = None             # (G, G) meters to nearest static obstacle
    sdf_grad_x: np.ndarray | None = None           # (G, G) unit gradient X
    sdf_grad_z: np.ndarray | None = None           # (G, G) unit gradient Z
    sdf_origin_x: float = 0.0
    sdf_origin_z: float = 0.0
    sdf_res_m: float = 0.15
    # Raw LiDAR summary for independent SafetyShield
    raw_lidar_valid: bool = False
    raw_lidar_ranges: np.ndarray | None = None
    raw_lidar_angle_min: float = -2.0943951
    raw_lidar_angle_step: float = 0.0116355
    raw_lidar_max_range: float = 35.0
    # Fused 3D Metric Depth horizontal obstacle points in robot [fwd, right] frame (M, 2)
    depth_pts_fr: np.ndarray | None = None
    # Open-vocabulary 2D+3D visual detections (Grounding-DINO + Metric Depth)
    visual_detections: list[VisualDetection] = field(default_factory=list)
    # Latest rare VLM fact (if any)
    vlm_fact: SemanticFact | None = None
    # Rolling spatial taboo anchors [(wx, wz, strength), ...] where oscillation/dead-end stops occurred
    taboo_points: list[tuple[float, float, float]] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    ground_risk: GroundRiskMap | None = None
    # In ego coordinates nf*forward + nr*right = distance at the drop.
    curb_edge_fr: tuple[float, float, float] | None = None
    # Current optical-axis depth for confirming ground under proposed side steps.
    passage_depth: np.ndarray | None = None
    passage_fov_deg: float = 0.0
