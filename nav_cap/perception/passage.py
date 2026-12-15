"""Route-aligned candidate passages observed from the robot's local sensors."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from nav_cap.types import WorldState


@dataclass(frozen=True, slots=True)
class Passage:
    offset_m: float     # target relative to the route, positive left
    shift_m: float      # change from the current course
    clearance_m: float  # minimum static clearance outside the robot disk
    social_m: float     # predicted edge separation at matched arrival times
    ground_cost: float
    feasible: bool
    ground_seen: bool


@dataclass(frozen=True, slots=True)
class PassageScan:
    options: tuple[Passage, ...]
    straight: Passage
    closing: bool
    previous_m: float | None


# The manoeuvre moves out smoothly before running parallel to the travel axis.
# These are preferences for the arc planner, never a substitute for collision checks.
_DISTANCE = np.linspace(.30, 4.2, 14)
_U = np.minimum(1., _DISTANCE / 2.4)
_BLEND = _U**2 * (3. - 2. * _U)
_SHIFTS = np.arange(-4, 5) * .40


def _ground_support(world: WorldState, dx: np.ndarray, dz: np.ndarray) -> np.ndarray:
    """Check the centre and both shoulders where the manoeuvre reaches full width."""
    depth = world.passage_depth
    if (depth is None or depth.ndim != 2 or min(depth.shape) < 32
            or not 0. < world.passage_fov_deg < 180.):
        return np.zeros(len(dx), dtype=bool)
    h, w = depth.shape
    focal = .5 * w / math.tan(math.radians(world.passage_fov_deg) * .5)
    sn, cs = math.sin(world.ego.yaw), math.cos(world.ego.yaw)
    shoulders = np.array([-.9, 0., .9]) * world.ego.robot_radius
    section = (_DISTANCE >= 1.8) & (_DISTANCE <= 3.3)
    px = dx[:, section, None] + world.road.left_nx * shoulders
    pz = dz[:, section, None] + world.road.left_nz * shoulders
    # Same level RGB-D extrinsics as the local surface and obstacle projections.
    front = sn * px - cs * pz - .25
    right = cs * px + sn * pz
    scale = focal / np.maximum(front, .1)
    u = np.floor(w * .5 + scale * right).astype(int)
    v = np.floor(h * .5 + scale * .66).astype(int)
    visible = (front > .65) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
    seen = np.zeros_like(front)
    seen[visible] = depth[v[visible], u[visible]]
    height = seen * (v + .5 - h * .5) / focal
    support = visible & np.isfinite(seen) & (np.abs(height - .66) < .065)
    return np.all(support.mean(axis=1) >= .60, axis=1)


def scan_passages(world: WorldState, previous_m: float | None = None) -> PassageScan | None:
    """Compare candidate corridors using a common space and time reference."""
    ego, road, tl = world.ego, world.road, world.traffic
    if (not world.raw_lidar_valid or road.scene_is_indoor or road.online_intersection_mode or road.online_crosswalk_active
            or road.next_turn_dist_m < _DISTANCE[-1] or abs(road.heading_err_rad) > .85
            or tl.crosswalk_detected or tl.incoming_cross_traffic
            or tl.state not in ("NONE", "GREEN") or world.goal.dist_m < 3.
            or world.diagnostics.get("water_hazard_ahead") or ego.pose_confidence < .4):
        return None
    people = [a for a in world.agents if a.agent_type in ("PED", "BIKE") and a.visual_confirmed
              and .3 < a.rel_forward and a.dist_m < 6.5]
    if not people and road.front_clear_m > _DISTANCE[-1]:
        return None

    # Robot-centred, route-aligned offsets avoid reversing the chosen side
    # when the camera rotates. Retain the current course as the reference.
    coarse = road.mission_corridor_width_m > 2.4
    shifts = _SHIFTS if coarse else _SHIFTS * .5
    lat = shifts[:, None] * _BLEND
    dx = road.tangent_x * _DISTANCE + road.left_nx * lat
    dz = road.tangent_z * _DISTANCE + road.left_nz * lat
    x, z = ego.x + dx, ego.z + dz
    radius = ego.robot_radius
    clearance = np.full(len(shifts), 6.)
    grid = world.sdf_grid
    if grid is not None and grid.size:
        gx = np.floor((x - world.sdf_origin_x) / world.sdf_res_m).astype(int)
        gz = np.floor((z - world.sdf_origin_z) / world.sdf_res_m).astype(int)
        valid = (gx >= 0) & (gx < grid.shape[1]) & (gz >= 0) & (gz < grid.shape[0])
        samples = np.zeros_like(x)
        samples[valid] = grid[gz[valid], gx[valid]]
        clearance = samples.min(axis=1) - radius
    elif not people:
        return None

    if world.curb_edge_fr is not None:
        nf, nr, dist = world.curb_edge_fr
        sn, cs = math.sin(ego.yaw), math.cos(ego.yaw)
        curb = dist - nf * (sn * dx - cs * dz) - nr * (cs * dx + sn * dz)
        clearance = np.minimum(clearance, curb.min(axis=1) - radius)
    ground = np.zeros(len(shifts))
    if world.ground_risk is not None:
        samples = world.ground_risk.sample(x, z)
        ground = .65 * samples.max(axis=1) + .35 * samples.mean(axis=1)

    # Match the body positions at the same instants. Clamp the extrapolation
    # horizon so a transient tracker velocity cannot close every path far ahead.
    social = np.full(len(shifts), 6.)
    closing = False
    t = np.minimum(_DISTANCE / max(.55, abs(ego.speed)), 2.)
    for a in people:
        vx = a.vx if a.age_frames >= 2 else 0.
        vz = a.vz if a.age_frames >= 2 else 0.
        px = a.x + vx * t
        pz = a.z + vz * t
        gap = np.hypot(x - px, z - pz).min(axis=1) - radius - a.radius
        social = np.minimum(social, gap)
        # Waiting is only an option if someone is actually moving into the path.
        dot = (a.x - ego.x) * vx + (a.z - ego.z) * vz
        if dot < -.25 * a.dist_m and gap[len(shifts) // 2] < .60:
            closing = True

    # A range sensor can see through an opening that does not contain a
    # traversable floor. Bound unverified diversions by the body's diameter.
    support = _ground_support(world, dx, dz)
    options = []
    limit = min(2.10, road.mission_corridor_width_m * .5 - .10)
    for i, shift in enumerate(shifts):
        offset = float(road.center_offset_m + shift)
        flank = road.left_clear_m if shift > 0 else road.right_clear_m
        # Do not trade a wide, uncertain detour for the opportunity to let
        # someone cross. Preserve the option of moving back towards the route.
        reach = 2. * radius
        if support[i] and not closing:
            reach += radius
        envelope = max(reach, abs(road.center_offset_m))
        ok = (abs(offset) <= envelope and abs(shift) <= reach and clearance[i] >= .10 and ground[i] < .65 and social[i] >= .18
              and abs(offset) <= limit and shift * road.veh_lane_side <= 0.
              and (not shift or flank > radius + abs(shift) * .5))
        options.append(Passage(offset, float(shift), float(clearance[i]), float(social[i]),
                               float(ground[i]), bool(ok), bool(support[i])))
    return PassageScan(tuple(options), options[len(options) // 2], closing, previous_m)
