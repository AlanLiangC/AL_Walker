"""Physical DynamicTrackerSkill: Pure-Code 2D LiDAR Clustering + SORT-2D + Emergent Groups.

Zero neural networks, zero ground truth. Extracts moving/temporary foreground
objects from 2D LiDAR against the persistent static occupancy map, tracks their
(x, z, vx, vz) via constant-velocity Kalman filters with Hungarian matching,
computes analytical TTC, and clusters nearby co-moving or stationary pedestrians
into emergent SocialGroupHulls to prevent `group-cut` violations.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment

from nav_cap.perception.local_manifold import LocalManifoldSkill
from nav_cap.types import EgoState, RawSensorBundle, RoadGeometry, SocialGroupHull, TrackedAgent, VisualDetection


@dataclass
class _KalmanTrack:
    track_id: int
    x: float
    z: float
    init_x: float
    init_z: float
    vx: float
    vz: float
    radius: float
    span_m: float
    age: int = 1
    missed: int = 0
    hits: int = 1
    max_disp: float = 0.0
    visual_type: str = ""
    visual_ttl: int = 0


def compute_analytical_ttc(
    ego_x: float,
    ego_z: float,
    ego_vx: float,
    ego_vz: float,
    obs_x: float,
    obs_z: float,
    obs_vx: float,
    obs_vz: float,
    combined_radius: float,
) -> float:
    rx = obs_x - ego_x
    rz = obs_z - ego_z
    vx = obs_vx - ego_vx
    vz = obs_vz - ego_vz
    dist2 = rx * rx + rz * rz
    if dist2 <= combined_radius * combined_radius:
        return 0.0
    vv = vx * vx + vz * vz
    rv = rx * vx + rz * vz
    if vv < 1e-6 or rv >= 0.0:
        return 99.0
    disc = rv * rv - vv * (dist2 - combined_radius * combined_radius)
    if disc < 0.0:
        return 99.0
    t = (-rv - math.sqrt(disc)) / vv
    return float(t) if t >= 0.0 else 99.0


class DynamicTrackerSkill:
    """Pure-geometry 2D LiDAR multi-object tracker and emergent social-group detector."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.jump_m = float(cfg.get("cluster_jump_m", 0.38))
        self.euclid_m = float(cfg.get("cluster_euclid_m", 0.50))
        self.group_link_dist_m = float(cfg.get("group_link_dist_m", 1.95))
        self.group_vel_diff_mps = float(cfg.get("group_vel_diff_mps", 0.55))
        self.preserve_close_visual_tracks = bool(cfg.get("preserve_close_visual_tracks", False))
        self.reset()

    def reset(self) -> None:
        self._tracks: list[_KalmanTrack] = []
        self._next_id = 1
        self._last_time = -1.0

    def _extract_clusters(
        self,
        ego: EgoState,
        obs: RawSensorBundle,
        manifold_skill: LocalManifoldSkill,
    ) -> list[tuple[float, float, float, float]]:
        """Returns foreground clusters: [(wx, wz, est_radius, chord_span)]."""
        if not obs.lidar_valid or len(obs.lidar_ranges) == 0:
            return []
        ranges = obs.lidar_ranges
        n = len(ranges)
        angles = obs.lidar_angle_min + np.arange(n, dtype=np.float32) * obs.lidar_angle_step
        valid = np.isfinite(ranges) & (ranges > 0.15) & (ranges < min(18.0, obs.lidar_max_range * 0.94))
        idx = np.nonzero(valid)[0]
        if len(idx) == 0:
            return []

        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        rx, rz = math.cos(ego.yaw), math.sin(ego.yaw)
        sx = ego.x + fx * obs.lidar_forward_offset
        sz = ego.z + fz * obs.lidar_forward_offset

        r = ranges[idx]
        a = angles[idx]
        wx = sx + (fx * np.cos(a) + rx * np.sin(a)) * r
        wz = sz + (fz * np.cos(a) + rz * np.sin(a)) * r
        close_visual = [
            t for t in self._tracks
            if self.preserve_close_visual_tracks and t.visual_type in ("PED", "BIKE")
            and t.visual_ttl > 0 and t.hits >= 4 and math.hypot(t.x - ego.x, t.z - ego.z) < 3.2
        ]

        # Segment contiguous polar beams into clusters
        clusters_raw: list[list[int]] = [[0]]
        for k in range(1, len(idx)):
            prev = k - 1
            step_gap = int(idx[k] - idx[prev])
            dr = abs(float(r[k] - r[prev]))
            d_euclid = math.hypot(float(wx[k] - wx[prev]), float(wz[k] - wz[prev]))
            if step_gap <= 3 and dr < self.jump_m and d_euclid < self.euclid_m:
                clusters_raw[-1].append(k)
            else:
                clusters_raw.append([k])

        detections: list[tuple[float, float, float, float]] = []
        for group in clusters_raw:
            pts_x = wx[group]
            pts_z = wz[group]
            cx = float(np.mean(pts_x))
            cz = float(np.mean(pts_z))
            span = math.hypot(float(pts_x[-1] - pts_x[0]), float(pts_z[-1] - pts_z[0]))

            # Reject large continuous walls/buildings/fences (> 4.5m) or tiny 1-ray pole speckles
            if span > 4.5 or (len(group) <= 2 and span < 0.14):
                continue
            # Reject persistent static architecture/poles/planters already represented in the static SDF
            # Within 3.5m near-field, require much higher static persistence (0.86) so emerging/standing
            # pedestrians next to walls or work zones are never suppressed!
            d_ray = math.hypot(cx - sx, cz - sz) + 1e-6
            static_votes = sum(
                1 for px, pz in zip(pts_x, pts_z) if manifold_skill.is_static_cell(float(px), float(pz), threshold=0.62)
            )
            static_ratio = static_votes / max(1, len(group))
            static_cut = 0.86 if d_ray < 3.5 else 0.72
            known_person = span < 1.20 and any(math.hypot(cx - t.x, cz - t.z) < 0.62 for t in close_visual)
            if static_ratio > static_cut and not known_person:
                continue
            if len(group) == 1 and float(r[group[0]]) > 6.5:
                continue

            # Push centroid slightly behind front-surface hit along ray to approximate center of cylinder/body
            est_r = float(np.clip(span * 0.50, 0.26, 1.25))
            ux = (cx - sx) / d_ray
            uz = (cz - sz) / d_ray
            center_x = cx + ux * min(est_r * 0.42, 0.32)
            center_z = cz + uz * min(est_r * 0.42, 0.32)
            detections.append((center_x, center_z, est_r, span))
        return detections

    def _classify_track(self, tr: _KalmanTrack) -> str:
        # Visually confirmed pedestrians/cyclists/vehicles stay rock-solid even when standing still!
        if tr.visual_ttl > 0 and tr.visual_type in ("PED", "BIKE", "VEH"):
            return tr.visual_type
        spd = math.hypot(tr.vx, tr.vz)
        # If observed for >= 5 frames with virtually no net world displacement, it's static/stationary
        if tr.age >= 5 and tr.max_disp < 0.22 and spd < 0.22:
            return "STATIC_TEMP"
        if tr.span_m >= 1.95 or spd >= 3.2:
            return "VEH"
        if (0.95 <= tr.span_m < 1.95 and spd >= 1.3) or (1.95 <= spd < 3.2):
            return "BIKE"
        if tr.span_m <= 1.05:
            return "PED"
        return "STATIC_TEMP"

    def update(
        self,
        ego: EgoState,
        road: RoadGeometry,
        obs: RawSensorBundle,
        manifold_skill: LocalManifoldSkill,
        visual_detections: list[VisualDetection] | None = None,
    ) -> tuple[list[TrackedAgent], list[SocialGroupHull]]:
        dt = obs.step_dt if self._last_time < 0 else float(np.clip(obs.sim_time - self._last_time, 0.01, 0.5))
        self._last_time = obs.sim_time

        # 1. Predict existing tracks with gentle velocity damping during coasting (anti-flicker)
        for tr in self._tracks:
            tr.x += tr.vx * dt
            tr.z += tr.vz * dt
            damp = 0.90 if tr.missed > 0 else 0.97
            tr.vx *= damp
            tr.vz *= damp
            tr.missed += 1
            if tr.visual_ttl > 0:
                tr.visual_ttl -= 1

        # 2. Extract foreground LiDAR clusters
        dets = self._extract_clusters(ego, obs, manifold_skill)

        # 3. Hungarian association (LiDAR clusters)
        matched_tracks: set[int] = set()
        matched_dets: set[int] = set()
        if self._tracks and dets:
            cost = np.full((len(self._tracks), len(dets)), 1e3, dtype=np.float32)
            for i, tr in enumerate(self._tracks):
                for j, (dx, dz, _, _) in enumerate(dets):
                    dist = math.hypot(tr.x - dx, tr.z - dz)
                    if dist < 1.35:
                        cost[i, j] = dist
            row_ind, col_ind = linear_sum_assignment(cost)
            for r_i, c_j in zip(row_ind, col_ind):
                if cost[r_i, c_j] < 1.35:
                    tr = self._tracks[r_i]
                    dx, dz, er, span = dets[c_j]
                    alpha_pos = 0.55
                    # Damp velocity updates during fast ego yaw rotation to avoid false static-pole velocity
                    alpha_vel = 0.14 if abs(ego.yaw_rate) > 0.45 else 0.32
                    meas_vx = (dx - tr.x) / dt
                    meas_vz = (dz - tr.z) / dt
                    meas_spd = math.hypot(meas_vx, meas_vz)
                    if meas_spd > 8.0:
                        scale = 8.0 / meas_spd
                        meas_vx *= scale
                        meas_vz *= scale
                    tr.x = tr.x + alpha_pos * (dx - tr.x)
                    tr.z = tr.z + alpha_pos * (dz - tr.z)
                    tr.vx = (1.0 - alpha_vel) * tr.vx + alpha_vel * meas_vx
                    tr.vz = (1.0 - alpha_vel) * tr.vz + alpha_vel * meas_vz
                    tr.max_disp = max(tr.max_disp, math.hypot(tr.x - tr.init_x, tr.z - tr.init_z))
                    tr.radius = 0.7 * tr.radius + 0.3 * er
                    tr.span_m = 0.7 * tr.span_m + 0.3 * span
                    tr.age += 1
                    tr.hits += 1
                    tr.missed = 0
                    if (self.preserve_close_visual_tracks and tr.visual_type in ("PED", "BIKE")
                            and tr.visual_ttl > 0 and span < 1.20 and math.hypot(tr.x - ego.x, tr.z - ego.z) < 3.2):
                        tr.visual_ttl = max(tr.visual_ttl, 5)
                    matched_tracks.add(r_i)
                    matched_dets.add(c_j)

        # 4. Spawn new tracks for unmatched LiDAR detections
        for j, (dx, dz, er, span) in enumerate(dets):
            if j not in matched_dets:
                self._tracks.append(
                    _KalmanTrack(
                        track_id=self._next_id,
                        x=dx,
                        z=dz,
                        init_x=dx,
                        init_z=dz,
                        vx=0.0,
                        vz=0.0,
                        radius=er,
                        span_m=span,
                    )
                )
                self._next_id += 1

        # 4b. Multi-modal Visual-LiDAR Fusion: fuse Open-Vocab Grounding-DINO + 3D Depth detections!
        # Confirms standing/moving humans, cyclists & vehicles and prevents static-grid suppression flicker.
        if visual_detections:
            for vd in visual_detections:
                min_s = 0.28 if (vd.category == "PED" and vd.dist_m < 6.0) else 0.34
                if vd.category not in ("PED", "BIKE", "VEH") or vd.dist_m > 14.0 or vd.score < min_s:
                    continue
                best_tr: _KalmanTrack | None = None
                best_d = 1.25
                for tr in self._tracks:
                    # Never swallow a visually detected PED into a confirmed BIKE/VEH track!
                    if tr.visual_ttl > 0 and tr.visual_type and tr.visual_type != vd.category:
                        continue
                    d = math.hypot(tr.x - vd.wx, tr.z - vd.wz)
                    if d < best_d:
                        best_d = d
                        best_tr = tr
                if best_tr is not None:
                    best_tr.visual_type = vd.category
                    best_tr.visual_ttl = 10
                    # If LiDAR didn't see this track on this frame (e.g. standing ped in static grid),
                    # smoothly update its position & velocity from 3D Depth projection!
                    if best_tr.missed > 0:
                        mvx = float(np.clip((vd.wx - best_tr.x) / max(dt, 0.05), -4.0, 4.0))
                        mvz = float(np.clip((vd.wz - best_tr.z) / max(dt, 0.05), -4.0, 4.0))
                        best_tr.x = 0.65 * best_tr.x + 0.35 * vd.wx
                        best_tr.z = 0.65 * best_tr.z + 0.35 * vd.wz
                        best_tr.vx = 0.78 * best_tr.vx + 0.22 * mvx
                        best_tr.vz = 0.78 * best_tr.vz + 0.22 * mvz
                        best_tr.missed = 0
                        best_tr.hits += 1
                        best_tr.age += 1
                else:
                    self._tracks.append(
                        _KalmanTrack(
                            track_id=self._next_id,
                            x=vd.wx,
                            z=vd.wz,
                            init_x=vd.wx,
                            init_z=vd.wz,
                            vx=0.0,
                            vz=0.0,
                            radius=vd.radius,
                            span_m=vd.radius * 2.0,
                            age=2,
                            missed=0,
                            hits=2,
                            visual_type=vd.category,
                            visual_ttl=10,
                        )
                    )
                    self._next_id += 1

        # Keep a visually confirmed nearby person through short dropout, with
        # the label renewed only by a real cluster or another visual detection.
        close_coasting = {
            t.track_id for t in self._tracks
            if self.preserve_close_visual_tracks and t.visual_type in ("PED", "BIKE")
            and t.visual_ttl > 0 and t.hits >= 4 and math.hypot(t.x - ego.x, t.z - ego.z) < 2.4
        }
        self._tracks = [t for t in self._tracks if t.missed <= 6 or t.track_id in close_coasting]

        # 5. Convert to TrackedAgent list (full 240-deg pure-sensor LiDAR + RGB-D FOV!)
        fx, fz = math.sin(ego.yaw), -math.cos(ego.yaw)
        lnx, lnz = -math.cos(ego.yaw), -math.sin(ego.yaw)  # left of ego forward
        ego_vx, ego_vz = fx * ego.speed, fz * ego.speed

        agents: list[TrackedAgent] = []
        for tr in self._tracks:
            dx = tr.x - ego.x
            dz = tr.z - ego.z
            dist = math.hypot(dx, dz)
            if dist > 12.0:
                continue
            rel_fwd = dx * fx + dz * fz
            rel_left = dx * lnx + dz * lnz
            # Immediate Frame-1 exposure for near-field front hazards (<3.4m) so occluded lunging
            # pedestrians/cyclists enter TTC braking with ZERO 2-frame lag!
            near_front_emerg = (dist < 3.4 and rel_fwd > -0.15 and abs(rel_left) < 2.2 and tr.missed == 0)
            # Anti-flicker: coast confirmed tracks smoothly for up to 3 missed frames (~0.3s)
            if (tr.missed > 3 and tr.track_id not in close_coasting) or (
                tr.hits < 2 and tr.visual_ttl <= 0 and not near_front_emerg
            ):
                continue
            # Full physical 240-deg LiDAR FOV (pure sensor-inferred, zero GT!)
            bearing = abs(math.atan2(rel_left, rel_fwd))
            if bearing > math.radians(125.0) and dist > 2.5:
                continue
            spd = math.hypot(tr.vx, tr.vz)
            agent_type = self._classify_track(tr)
            # Only expose genuinely moving or visually-confirmed humans/vehicles; static street props live in SDF
            if agent_type == "STATIC_TEMP" and dist > 2.5:
                continue
            eff_r = 0.32 if agent_type == "PED" else tr.radius
            surf_dist = max(0.0, dist - ego.robot_radius - eff_r)
            ttc = compute_analytical_ttc(
                ego.x, ego.z, ego_vx, ego_vz, tr.x, tr.z, tr.vx, tr.vz, ego.robot_radius + eff_r + 0.08
            )
            along_route = tr.vx * road.tangent_x + tr.vz * road.tangent_z
            cross_route = abs(tr.vx * road.left_nx + tr.vz * road.left_nz)
            is_oncoming = along_route < -0.25 and rel_fwd > -0.5
            is_crossing = cross_route > 0.35 and cross_route > abs(along_route) * 0.8

            agents.append(
                TrackedAgent(
                    track_id=tr.track_id,
                    x=tr.x,
                    z=tr.z,
                    vx=tr.vx,
                    vz=tr.vz,
                    speed=spd,
                    radius=eff_r,
                    rel_forward=rel_fwd,
                    rel_left=rel_left,
                    dist_m=dist,
                    surface_dist_m=surf_dist,
                    ttc_s=ttc,
                    agent_type=agent_type,  # type: ignore[arg-type]
                    is_oncoming=is_oncoming,
                    is_crossing=is_crossing,
                    age_frames=tr.age,
                    visual_confirmed=(tr.visual_ttl > 0),
                )
            )

        agents.sort(key=lambda a: a.dist_m)
        groups = self._cluster_emergent_groups(ego, agents)
        return agents, groups

    def _cluster_emergent_groups(self, ego: EgoState, agents: list[TrackedAgent]) -> list[SocialGroupHull]:
        """Full sensor-FOV emergent social-group clustering (co-moving & visually-confirmed chat pairs)."""
        peds = [a for a in agents if a.agent_type == "PED" and a.dist_m < 10.0]
        n = len(peds)
        if n < 2:
            return []

        parent = list(range(n))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(n):
            for j in range(i + 1, n):
                d = math.hypot(peds[i].x - peds[j].x, peds[i].z - peds[j].z)
                dv = math.hypot(peds[i].vx - peds[j].vx, peds[i].vz - peds[j].vz)
                # Co-moving pair or stationary chat circle / queue
                if 0.45 <= d <= self.group_link_dist_m and dv <= self.group_vel_diff_mps:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[ri] = rj

        buckets: dict[int, list[TrackedAgent]] = {}
        for i in range(n):
            buckets.setdefault(find(i), []).append(peds[i])

        hulls: list[SocialGroupHull] = []
        gid = 1
        for members in buckets.values():
            if len(members) < 2:
                continue
            # Find farthest pair as capsule endpoints
            best_d = -1.0
            a0, b0 = members[0], members[1]
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    d = math.hypot(members[i].x - members[j].x, members[i].z - members[j].z)
                    if d > best_d:
                        best_d = d
                        a0, b0 = members[i], members[j]
            cx = float(np.mean([m.x for m in members]))
            cz = float(np.mean([m.z for m in members]))
            vx = float(np.mean([m.vx for m in members]))
            vz = float(np.mean([m.vz for m in members]))
            dist_ego = math.hypot(cx - ego.x, cz - ego.z)
            hulls.append(
                SocialGroupHull(
                    group_id=gid,
                    cx=cx,
                    cz=cz,
                    ax=a0.x,
                    az=a0.z,
                    bx=b0.x,
                    bz=b0.z,
                    vx=vx,
                    vz=vz,
                    radius=max(0.75, ego.robot_radius + 0.42),
                    member_count=len(members),
                    dist_m=dist_ego,
                )
            )
            gid += 1
        hulls.sort(key=lambda g: g.dist_m)
        return hulls
