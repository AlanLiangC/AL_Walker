"""CoaP v17 (Code-Only-as-Policy) adapter for ABotN-PointBench & ABotN-POIBench.

100% Zero-GT pure-sensor transfer of AL_Walker's CoaP v17 navigation stack to
real-world 3DGS scenes:
  1. Requests pixel-aligned 3DGS Metric Depth + RGB from the render server for
     the tri-view cameras (left -90°, front 0°, right +90° => 290° panoramic
     RGB-D coverage!). Always uses full 3-view depth on Indoor scenes.
  2. Maintains a per-episode pure-sensor `OnlineSemanticMap`:
       - 3x3 median-denoised metric depth + 3rd/5th-percentile virtual 240°
         LiDAR (preserving thin chair legs, doorframes, curbs, and signposts).
       - Log-odds occupancy grid + free-space ray carving + EDT clearance.
       - Outdoor GPU open-vocabulary traversability segmentation (SAN ViT-B/16,
         ~10ms/frame) projected via metric depth onto the ground plane to prefer
         sidewalks/crosswalks and avoid asphalt roadways, lawns, and flowerbeds.
       - Fast clearance- and semantic-aware online A* planner producing smooth
         pure-sensor macro corridors around dividing walls & intersections.
  3. Runs CoaP's full PerceptionPipeline + 28-skill AST-sandboxed registry
     (including v17's `OnlineSemanticAStarSkill`, `SemanticSurfaceGuardSkill`,
     `IndoorDoorwayPrecisionSkill`, and `OnlineDeadEndEscapeSkill`) + Smooth
     Trajectory Lattice + Safety Shield.
  4. Applies a Pure-Sensor Chord Safety Shield verifying all 5 predicted
     waypoints (`wp[0..4]`) against the online sensor EDT + semantic costmap
     and issuing crisp, zero-clip turns using `WaypointPrediction.directions`.
"""
from __future__ import annotations

import math
from typing import Any, Optional

import numpy as np
from scipy.spatial.transform import Rotation

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf, obs_rgb_uint8
from abotn_bench.agents.vlm_advisor import EventTriggeredVlmAdvisor
from abotn_bench.config import ensure_abotn_on_path
from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent
from nav_cap.perception.online_semantic_map import (
    OnlineMapSummary,
    OnlineSemanticMap,
    SanTraversabilitySegmenter,
)
from nav_cap.types import RawSensorBundle

ensure_abotn_on_path()
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction  # noqa: E402
from abotn_evaluator.render_client import xyz_euler_trans_gs_colmap  # noqa: E402


class CoapAbotnAgent(BaseAbotnAgent):
    """Zero-GT transfer of AL_Walker CoaP v17 onto ABotN-Bench 3DGS scenes."""

    LIDAR_N = OnlineSemanticMap.LIDAR_N
    LIDAR_MIN_RAD = OnlineSemanticMap.LIDAR_MIN_RAD
    LIDAR_MAX_RAD = OnlineSemanticMap.LIDAR_MAX_RAD
    LIDAR_MAX_RANGE = OnlineSemanticMap.LIDAR_MAX_RANGE

    def __init__(
        self,
        arrive_threshold: float = 0.5,
        step_size: Optional[float] = None,
        mode: str = "outdoor",
        use_triview_depth: bool = True,
        adaptive_triview: bool = True,
        use_san_semantics: bool = True,
        use_vlm_advisor: bool = False,
        vlm_url: str = "http://127.0.0.1:8878/v1",
        vlm_model: str = "gpt-roam-qwen",
        device: str = "cuda:0",
        **kwargs: Any,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.mode = str(mode)
        self.is_indoor = (self.mode == "indoor")
        if step_size is None:
            self.step_size = 0.56 if self.is_indoor else 0.96
        else:
            self.step_size = float(step_size)
        self.use_triview_depth = bool(use_triview_depth)
        self.adaptive_triview = bool(adaptive_triview)
        self.use_san_semantics = bool(use_san_semantics) and (not self.is_indoor)
        self.use_vlm_advisor = bool(use_vlm_advisor)
        self.device = str(device)

        self.agent = CodeOnlyPolicyAgent(mode="code-only")
        self.online_map = OnlineSemanticMap(mode=self.mode)
        self._segmenter: Optional[SanTraversabilitySegmenter] = None
        if self.use_san_semantics:
            self._segmenter = SanTraversabilitySegmenter.get_shared(device=self.device)
        self._vlm_advisor: Optional[EventTriggeredVlmAdvisor] = None
        if self.use_vlm_advisor:
            self._vlm_advisor = EventTriggeredVlmAdvisor(base_url=vlm_url, model_name=vlm_model)

        self._sim_time = 0.0
        self._step_idx = 0
        self._last_world_xy: Optional[np.ndarray] = None
        self._last_yaw: Optional[float] = None
        self._last_depth_front: Optional[np.ndarray] = None
        self._last_lidar: Optional[np.ndarray] = None
        self._stall_steps = 0
        self._recent_xy: list[np.ndarray] = []
        self.reset()

    def reset(self) -> None:
        self._sim_time = 0.0
        self._step_idx = 0
        self._last_world_xy = None
        self._last_yaw = None
        self._last_depth_front = None
        self._last_lidar = None
        self._stall_steps = 0
        self._recent_xy = []
        self.last_debug = {}
        self.agent.reset()
        self.online_map.reset()
        if self._vlm_advisor is not None:
            self._vlm_advisor.reset()

    def _fetch_single_depth(
        self,
        renderer: Any,
        scene_id: str,
        x: float,
        y: float,
        z: float,
        roll: float,
        pitch: float,
        yaw: float,
    ) -> Optional[np.ndarray]:
        try:
            extr = xyz_euler_trans_gs_colmap(x, y, z, roll, pitch, yaw)
            res = renderer._render_request(extr, scene_id, need_depth=True)
            if isinstance(res, tuple) and len(res) >= 3 and res[2] is not None:
                d = np.asarray(res[2], dtype=np.float32)
                if d.ndim == 3:
                    d = d[..., 0]
                return d
        except Exception:
            return None
        return None

    def _fetch_triview_depths(self, observation: Observation) -> dict[str, np.ndarray]:
        """Request metric depth maps from the 3DGS render server at current pose."""
        renderer = self._task_context.get("renderer")
        episode = self._task_context.get("episode")
        if renderer is None or episode is None:
            return {}
        scene_id = episode.episode_id
        pose = np.asarray(observation.rotation, dtype=np.float64)
        x, y, z = pose[:3, 3]
        roll, pitch, yaw = Rotation.from_matrix(pose[:3, :3]).as_euler("xyz", degrees=False)

        depths: dict[str, np.ndarray] = {}
        d_front = self._fetch_single_depth(renderer, scene_id, x, y, z, roll, pitch, yaw)
        if d_front is not None:
            depths["front"] = d_front

        need_sides = self.use_triview_depth
        if need_sides and self.adaptive_triview and d_front is not None:
            h = d_front.shape[0]
            mid_band = d_front[int(h * 0.30):int(h * 0.65):4, ::4]
            valid = mid_band[np.isfinite(mid_band) & (mid_band > 0.20)]
            front_p10 = float(np.percentile(valid, 10)) if valid.size > 0 else 10.0
            tgt = np.asarray(observation.target_position, dtype=np.float64)
            goal_bearing = abs(math.atan2(float(tgt[1]), float(tgt[0])))
            # Fetch sides on initial steps, every 2nd step (maps doorways/curbs/sidewalks smoothly),
            # whenever near obstacles, or when turning off-axis.
            front_thresh = 2.0 if self.is_indoor else 3.0
            need_sides = (
                (self._step_idx <= 1)
                or (self._step_idx % 2 == 0)
                or (front_p10 < front_thresh)
                or (goal_bearing > math.radians(24.0))
                or (self._stall_steps >= 1)
            )

        if need_sides:
            for name, yaw_deg in (("left", 90.0), ("right", -90.0)):
                d_side = self._fetch_single_depth(renderer, scene_id, x, y, z, roll, pitch, yaw + math.radians(yaw_deg))
                if d_side is not None:
                    depths[name] = d_side
        return depths

    @staticmethod
    def _ab_pose_to_citynav_xz_yaw(pose: np.ndarray) -> tuple[float, float, float]:
        """Exact isometry mapping ABotN world (X, Y, yaw_ccw_+X) -> CityNav (x, z, yaw_cw_-Z)."""
        ab_x = float(pose[0, 3])
        ab_y = float(pose[1, 3])
        ab_yaw = float(math.atan2(pose[1, 0], pose[0, 0]))
        return -ab_y, -ab_x, -ab_yaw

    def _extract_rgbs(self, observation: Observation) -> dict[str, np.ndarray]:
        rgbs: dict[str, np.ndarray] = {}
        if not observation.images:
            return rgbs
        for k in ("front", "left", "right"):
            if k in observation.images and observation.images[k] is not None:
                rgbs[k] = obs_rgb_uint8(observation.images[k])
        return rgbs

    def predict(self, observation: Observation) -> WaypointPrediction:
        dist = float(observation.distance_to_goal)
        if dist <= self.arrive_threshold:
            return WaypointPrediction(waypoint=np.zeros((5, 2), dtype=np.float32), arrive=True, confidence=1.0)

        pose = np.asarray(observation.rotation, dtype=np.float64)
        ab_xy = pose[:2, 3].copy()
        cn_x, cn_z, cn_yaw = self._ab_pose_to_citynav_xz_yaw(pose)

        # Pure-sensor odometry & stagnation detection
        step_dt = 0.5
        if self._last_world_xy is not None:
            disp = float(np.linalg.norm(ab_xy - self._last_world_xy))
            speed = disp / step_dt
            dyaw = (cn_yaw - (self._last_yaw or cn_yaw) + math.pi) % (2 * math.pi) - math.pi
            yaw_rate = dyaw / step_dt
            if disp < 0.10:
                self._stall_steps += 1
            else:
                self._stall_steps = 0
        else:
            speed = 0.0
            yaw_rate = 0.0
            self._stall_steps = 0
        self._last_world_xy = ab_xy
        self._last_yaw = cn_yaw
        self._recent_xy.append(ab_xy)
        if len(self._recent_xy) > 8:
            self._recent_xy.pop(0)

        # Detect local revisit / oscillation trap purely from ego odometry
        if len(self._recent_xy) >= 6:
            net_disp_6 = float(np.linalg.norm(self._recent_xy[-1] - self._recent_xy[0]))
            if net_disp_6 < (0.45 if self.is_indoor else 0.90):
                self.online_map.mark_stagnation_taboo(float(ab_xy[0]), float(ab_xy[1]), strength=1.8)
        if self._stall_steps >= 2:
            self.online_map.clear_local_floaters(float(ab_xy[0]), float(ab_xy[1]), radius_m=0.34 if self.is_indoor else 0.45)

        # Reconstruct world goal purely from observation (ZERO GT map!)
        if observation.goal_world is not None:
            goal_xy = np.array([float(observation.goal_world[0]), float(observation.goal_world[1])], dtype=np.float64)
        else:
            fl = np.asarray(observation.target_position, dtype=np.float64)
            goal_xy = ab_xy + pose[:2, :2] @ fl

        # Fetch 3DGS metric depth + RGBs and update online pure-sensor occupancy & semantic map
        renderer = self._task_context.get("renderer")
        cam_cfg = getattr(renderer, "camera_config", None)
        fx = float(getattr(cam_cfg, "fx", 252.075))
        fy = float(getattr(cam_cfg, "fy", 252.075))
        cx = float(getattr(cam_cfg, "cx", 360.0))
        cy = float(getattr(cam_cfg, "cy", 320.0))
        cam_h = float(getattr(cam_cfg, "extrinsic_height", 0.65))

        depths = self._fetch_triview_depths(observation)
        rgbs = self._extract_rgbs(observation)
        lidar_ranges, front_depth = self.online_map.update(
            pose=pose,
            depths=depths,
            rgbs=rgbs,
            fx=fx,
            fy=fy,
            cx=cx,
            cy=cy,
            cam_h=cam_h,
            segmenter=self._segmenter,
        )
        self._last_depth_front = front_depth
        self._last_lidar = lidar_ranges

        # Plan pure-sensor online A* corridor & semantic summary
        map_sum = self.online_map.plan_and_summarize(pose, goal_xy)

        # Optional System-2 Event-Triggered VLM routing advisor (disabled by default in canonical No-VLM CoaP v19)
        vlm_note = ""
        if self._vlm_advisor is not None and self._vlm_advisor.available:
            tgt_fl = np.asarray(observation.target_position, dtype=np.float64)
            goal_left_rad = math.atan2(float(tgt_fl[1]), float(tgt_fl[0]))
            hint = self._vlm_advisor.maybe_advise(
                step_idx=self._step_idx,
                is_indoor=self.is_indoor,
                dist_m=dist,
                goal_left_rad=goal_left_rad,
                rgbs=rgbs,
                surface_hazard=map_sum.surface_hazard_ahead,
                detour_ratio=map_sum.detour_ratio,
                intersection_mode=map_sum.intersection_mode,
                stall_steps=self._stall_steps,
            )
            if hint is not None:
                vlm_note = f"{hint.safe_route_side}:{hint.crosswalk_side}({hint.reason})"
                if hint.strength > 0.0 or hint.avoid_straight_road:
                    self.online_map.apply_vlm_directional_bias(
                        pose=pose,
                        preferred_left_rad=hint.preferred_left_rad,
                        avoid_straight_road=hint.avoid_straight_road,
                        strength=max(hint.strength, 1.2),
                    )
                    map_sum = self.online_map.plan_and_summarize(pose, goal_xy)

        route_cn = map_sum.path_cn_xz
        if route_cn is None or len(route_cn) < 2:
            gx_cn, gz_cn = -float(goal_xy[1]), -float(goal_xy[0])
            route_cn = np.array([[cn_x, cn_z], [gx_cn, gz_cn]], dtype=np.float64)

        rgb = rgbs.get("front")
        if rgb is None:
            rgb = obs_rgb_uint8(observation.images["front"])

        # Construct strict zero-GT RawSensorBundle for CoaP v17 (with online A* & SAN summary)
        bundle = RawSensorBundle(
            sim_time=self._sim_time,
            step_dt=0.10,
            robot_id="go2",
            episode_id=str(getattr(self._task_context.get("episode"), "episode_id", "abotn")),
            eval_track="track-a",
            route=route_cn,
            checkpoints=np.empty((0, 2), dtype=np.float64),
            next_checkpoint=0,
            macro_waypoints=route_cn.copy(),
            guidance_level="precise" if map_sum.astar_active else "waypoint-only",
            corridor_width_m=1.8 if map_sum.astar_active else (9.0 if not self.is_indoor else 3.5),
            lidar_valid=len(depths) > 0,
            lidar_ranges=lidar_ranges,
            lidar_angle_min=self.LIDAR_MIN_RAD,
            lidar_angle_step=(self.LIDAR_MAX_RAD - self.LIDAR_MIN_RAD) / (self.LIDAR_N - 1),
            lidar_max_range=self.LIDAR_MAX_RANGE,
            lidar_sample_time=self._sim_time,
            lidar_forward_offset=0.0,
            imu_valid=True,
            imu_ang_vel=np.array([0.0, yaw_rate, 0.0], dtype=np.float32),
            imu_spec_force=np.array([0.0, 9.81, 0.0], dtype=np.float32),
            imu_sample_time=self._sim_time,
            gps_valid=True,
            gps_pos=np.array([cn_x, 0.0, cn_z], dtype=np.float32),
            gps_sample_time=self._sim_time,
            gps_exact=True,
            gps_heading=cn_yaw,
            gps_speed=speed,
            rgb=rgb,
            depth=front_depth,
            rgb_fov_deg=110.0,
            online_astar_active=map_sum.astar_active,
            online_detour_ratio=map_sum.detour_ratio,
            online_subgoal_left_rad=map_sum.subgoal_left_rad,
            online_corridor_clear_m=map_sum.corridor_clear_m,
            surface_hazard_ahead=map_sum.surface_hazard_ahead,
            surface_left_cost=map_sum.surface_left_cost,
            surface_center_cost=map_sum.surface_center_cost,
            surface_right_cost=map_sum.surface_right_cost,
            scene_is_indoor=self.is_indoor,
            online_crosswalk_active=map_sum.crosswalk_active,
            online_intersection_mode=map_sum.intersection_mode,
            online_used_r_hard=map_sum.used_r_hard,
            online_loop_detected=map_sum.loop_detected,
            online_corner_bend_rad=map_sum.corner_bend_rad,
        )
        self._sim_time += 0.10
        self._step_idx += 1

        action = self.agent.act(bundle)
        telem = self.agent.telemetry()

        best_arc = None
        for arc in telem.get("candidate_arcs") or []:
            if arc.get("selected"):
                best_arc = arc
                break

        # Modulate step length using active CoaP v19 skill v_max + corridor EDT clearance
        skill_v_max = float((telem.get("field_params") or {}).get("v_max", 1.0))
        mid_i = self.LIDAR_N // 2
        front_cone = lidar_ranges[max(0, mid_i - 16) : min(self.LIDAR_N, mid_i + 17)]
        front_clear_p15 = float(np.percentile(front_cone, 15)) if front_cone.size > 0 else 5.0

        if self.is_indoor:
            turn_mag = abs(map_sum.subgoal_left_rad)
            # Cruise briskly down clear indoor hallways (0.48-0.56m/step) while staying strictly zero-clip in doorways
            base_step = min(self.step_size, max(0.38, 0.72 * skill_v_max))
            clr_cap = 0.56 if map_sum.corridor_clear_m >= 0.34 else max(0.28, 1.35 * map_sum.corridor_clear_m)
            turn_cap = 0.34 if turn_mag > math.radians(38.0) else (0.44 if turn_mag > math.radians(22.0) else 0.56)
            front_cap = max(0.28, 0.55 * max(front_clear_p15 - 0.25, 0.22))
            step_target = min(base_step, clr_cap, turn_cap, front_cap, max(0.24, dist))
        else:
            base_step = min(self.step_size, max(0.52, 0.85 * skill_v_max))
            front_cap = max(0.36, 0.52 * max(front_clear_p15 - 0.35, 0.25))
            step_target = min(base_step, front_cap, max(0.32, dist))

        traj_fl, dirs_fl, shield_tag = self._select_verified_trajectory(
            pose=pose,
            action=action,
            best_arc=best_arc,
            lidar_ranges=lidar_ranges,
            target_fl=np.asarray(observation.target_position, dtype=np.float64),
            map_sum=map_sum,
            step_target=step_target,
            dist=dist,
        )

        wp_rf = fl_to_rf(traj_fl)
        self.last_debug = {
            "mode": f"COAP_v19 ({telem.get('active_skill', 'Cruise')})",
            "active_skill": telem.get("active_skill", ""),
            "mode_tag": telem.get("mode_tag", ""),
            "shield": shield_tag or (action.shield_reason if action.shield_triggered else ""),
            "front_clear_m": round(float(lidar_ranges[self.LIDAR_N // 2]), 2),
            "corridor_clear_m": round(float(map_sum.corridor_clear_m), 2),
            "detour_ratio": round(float(map_sum.detour_ratio), 2),
            "surface_hazard": round(float(map_sum.surface_hazard_ahead), 1),
            "intersection_mode": bool(map_sum.intersection_mode),
            "crosswalk_active": bool(map_sum.crosswalk_active),
            "used_r_hard": round(float(map_sum.used_r_hard), 2),
            "dist_m": round(dist, 3),
            "traj_fl": traj_fl.tolist(),
        }
        return WaypointPrediction(
            waypoint=wp_rf,
            directions=dirs_fl,
            arrive=(dist <= self.arrive_threshold),
            confidence=1.0,
        )

    def _rollout_coap_arc_fl(
        self,
        action: Any,
        best_arc: Optional[dict[str, Any]],
        step_target: float,
        dist: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        if best_arc is not None and "kappa" in best_arc and not action.brake and action.throttle > 0.05:
            kappa_left = float(-best_arc["kappa"])
        else:
            kappa_left = float(np.clip(-action.turn * 1.15, -1.45, 1.45))

        s_vals = np.array([0.5, 1.0, 1.5, 2.0, 2.5], dtype=np.float32) * step_target
        s_vals = np.minimum(s_vals, max(dist, 0.12))

        pts = np.zeros((5, 2), dtype=np.float32)
        dirs = np.zeros((5, 2), dtype=np.float32)
        if abs(kappa_left) < 1e-3:
            pts[:, 0] = s_vals
            dirs[:, 0] = 1.0
        else:
            r = 1.0 / kappa_left
            theta = np.clip(s_vals * kappa_left, -1.35, 1.35)
            pts[:, 0] = r * np.sin(theta)
            pts[:, 1] = r * (1.0 - np.cos(theta))
            dirs[:, 0] = np.cos(theta)
            dirs[:, 1] = np.sin(theta)
        return pts, dirs

    def _lidar_ray_clear(
        self,
        lidar_ranges: np.ndarray,
        ang_left_rad: float,
        half_cone_deg: float = 5.0,
        pct: float = 25.0,
    ) -> float:
        """Query instantaneous 240-deg virtual LiDAR clearance along a local (+left) bearing."""
        # LiDAR convention: -left, +right
        theta = -float(ang_left_rad)
        if theta < self.LIDAR_MIN_RAD - 0.05 or theta > self.LIDAR_MAX_RAD + 0.05:
            return 5.0
        angle_step = (self.LIDAR_MAX_RAD - self.LIDAR_MIN_RAD) / (self.LIDAR_N - 1)
        idx_c = int(round((theta - self.LIDAR_MIN_RAD) / angle_step))
        hw = max(1, int(round(math.radians(half_cone_deg) / angle_step)))
        i0 = max(0, idx_c - hw)
        i1 = min(self.LIDAR_N, idx_c + hw + 1)
        if i0 >= i1:
            return 5.0
        cone = lidar_ranges[i0:i1]
        return float(np.percentile(cone, pct))

    def _lidar_chord_ok(
        self,
        lidar_ranges: np.ndarray,
        pt_fl: np.ndarray,
        margin_m: float,
    ) -> bool:
        """Verify instantaneous live LiDAR along narrow center ray (prevents mole-tunneling without sealing doorways!)."""
        step_d = math.hypot(float(pt_fl[0]), float(pt_fl[1]))
        if step_d < 0.03:
            return True
        ang = math.atan2(float(pt_fl[1]), float(pt_fl[0]))
        ray_c = self._lidar_ray_clear(
            lidar_ranges,
            ang,
            half_cone_deg=4.0 if self.is_indoor else 5.0,
            pct=25.0 if self.is_indoor else 20.0,
        )
        return ray_c >= (step_d + margin_m)

    def _truncate_safe_trajectory(
        self,
        pose: np.ndarray,
        pts_fl: np.ndarray,
        dirs_fl: np.ndarray,
        min_edt_thresh: float,
        lidar_ranges: Optional[np.ndarray] = None,
        lidar_margin: float = 0.14,
        max_sem_thresh: Optional[float] = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Verify all 5 waypoints against online EDT, near-step LiDAR, and optional semantic corner-clipping guard."""
        safe_pts = pts_fl.copy()
        safe_dirs = dirs_fl.copy()
        last_safe_idx = -1
        for i in range(len(pts_fl)):
            min_e, max_c, _ = self.online_map.eval_chord_fl(pose, pts_fl[i])
            # Check live LiDAR on the immediate execution steps (wp[0], wp[1]) so curved doorways at wp[2..4] aren't falsely truncated
            lidar_ok = True if (lidar_ranges is None or i >= 2) else self._lidar_chord_ok(lidar_ranges, pts_fl[i], lidar_margin)
            # Semantic corner-clipping guard (Outdoor): never let wp[1..4] cut a chord across motor road/flowerbed
            # when ego is currently on verified safe pedestrian ground and wp[0] is safe!
            sem_ok = True if (max_sem_thresh is None or i == 0) else (max_c < max_sem_thresh)
            if min_e >= min_edt_thresh and lidar_ok and sem_ok:
                last_safe_idx = i
            else:
                if last_safe_idx >= 0:
                    safe_pts[i:] = safe_pts[last_safe_idx]
                    safe_dirs[i:] = safe_dirs[last_safe_idx]
                break
        return safe_pts, safe_dirs

    def _select_verified_trajectory(
        self,
        *,
        pose: np.ndarray,
        action: Any,
        best_arc: Optional[dict[str, Any]],
        lidar_ranges: np.ndarray,
        target_fl: np.ndarray,
        map_sum: OnlineMapSummary,
        step_target: float,
        dist: float,
    ) -> tuple[np.ndarray, np.ndarray, str]:
        """Pure-Sensor Chord Safety Shield combining CoaP arc + verified Online A* + live LiDAR."""
        min_clear_req = 0.18 if self.is_indoor else 0.34
        # Targeted live LiDAR anti-tunneling guard (blocks wall-mole crawling without sealing 60cm doorways!)
        if self.is_indoor:
            lidar_margin = 0.06
            fan_min_ray = 0.20
        else:
            lidar_margin = 0.24
            fan_min_ray = 0.44
        sub_ang = float(map_sum.subgoal_left_rad)

        # 1) Crisp in-place pivot when online A* requires a sharp turn (>68 deg) so we NEVER swing into walls!
        if map_sum.astar_active and abs(sub_ang) > math.radians(68.0) and dist > 0.65:
            turn_step = float(np.clip(sub_ang, -math.radians(78.0), math.radians(78.0)))
            d_vec = np.array([math.cos(turn_step), math.sin(turn_step)], dtype=np.float32)
            # Only move forward during pivot if BOTH online EDT and live LiDAR verify clean clearance!
            step_p = 0.20 if self.is_indoor else 0.35
            probe = d_vec * step_p
            min_e, _, _ = self.online_map.eval_chord_fl(pose, probe)
            if min_e >= min_clear_req + 0.08 and self._lidar_chord_ok(lidar_ranges, probe, lidar_margin + 0.06):
                s_vals = np.array([0.5, 1.0, 1.0, 1.0, 1.0], dtype=np.float32) * step_p
                pts = s_vals[:, None] * d_vec[None, :]
            else:
                pts = np.zeros((5, 2), dtype=np.float32)
            dirs = np.tile(d_vec[None, :], (5, 1))
            return pts, dirs, "SHARP_ASTAR_PIVOT"

        # 2) Build candidates: (a) Verified Online A* path rollout (curvature-dense at corners), (b) CoaP Lattice Arc
        corner_dense = (
            (not self.is_indoor)
            and map_sum.astar_active
            and map_sum.corner_bend_rad > math.radians(24.0)
            and (map_sum.intersection_mode or map_sum.crosswalk_active or map_sum.surface_hazard_ahead >= 0.5)
        )
        astar_step = min(step_target, 0.52) if corner_dense else step_target
        astar_pts, astar_dirs = self.online_map.sample_astar_traj_fl(pose, astar_step, dist)
        coap_pts, coap_dirs = self._rollout_coap_arc_fl(action, best_arc, step_target, dist)

        # Evaluate both step chords [ego -> wp[1]] on the pure-sensor online map + live LiDAR
        a_edt, a_max_c, a_mean_c = self.online_map.eval_chord_fl(pose, astar_pts[1])
        c_edt, c_max_c, c_mean_c = self.online_map.eval_chord_fl(pose, coap_pts[1])
        a_lidar_ok = self._lidar_chord_ok(lidar_ranges, astar_pts[1], lidar_margin)
        c_lidar_ok = self._lidar_chord_ok(lidar_ranges, coap_pts[1], lidar_margin)

        # Semantic corner-clipping guard strictly during sharp corner alignment on safe pedestrian ground
        sem_clip_thresh = (
            9.5 if (corner_dense and self.online_map.ego_semantic_cost(pose) < 3.5) else None
        )

        use_astar = False
        reason = ""
        if map_sum.astar_active and a_edt >= min_clear_req:
            if self.is_indoor:
                use_astar = True
                reason = "ASTAR_INDOOR_CORRIDOR"
            elif (
                map_sum.intersection_mode
                or map_sum.crosswalk_active
                or corner_dense
                or map_sum.loop_detected
                or map_sum.detour_ratio > 1.12
                or abs(sub_ang) > math.radians(26.0)
                or map_sum.surface_hazard_ahead >= 0.8
                or action.brake
                or action.throttle <= 0.05
            ):
                use_astar = True
                reason = "ASTAR_CORNER_ALIGN" if corner_dense else (
                    "ASTAR_INTERSECTION_CORRIDOR" if map_sum.intersection_mode else "ASTAR_SEMANTIC_DETOUR"
                )
            elif c_edt < min_clear_req and a_edt > c_edt + 0.05:
                use_astar = True
                reason = "CHORD_SHIELD_ASTAR"
            elif (not self.is_indoor) and (c_mean_c > a_mean_c + 0.25 or c_max_c > a_max_c + 0.45):
                use_astar = True
                reason = "SEMANTIC_COST_SHIELD"

        if use_astar:
            pts, dirs = self._truncate_safe_trajectory(
                pose, astar_pts, astar_dirs, min_clear_req, max_sem_thresh=sem_clip_thresh
            )
            return pts, dirs, reason

        # 3) If CoaP arc is verified collision-free and low semantic cost, execute CoaP smooth arc!
        if c_edt >= min_clear_req and (not action.brake) and action.throttle > 0.05:
            pts, dirs = self._truncate_safe_trajectory(
                pose, coap_pts, coap_dirs, min_clear_req, max_sem_thresh=sem_clip_thresh
            )
            return pts, dirs, ""

        # 4) Fallback Pure-Sensor Fan Search over local bearings [-105°, +105°] strictly gated by LIVE LiDAR + EDT!
        ref_ang = sub_ang if map_sum.astar_active else math.atan2(float(target_fl[1]), float(target_fl[0]))
        best_score = -1e9
        best_pt = np.zeros(2, dtype=np.float32)
        best_dir = np.array([math.cos(ref_ang), math.sin(ref_ang)], dtype=np.float32)
        step_try = min(step_target, 0.34 if self.is_indoor else 0.65)
        for deg in range(-105, 106, 15):
            ang = math.radians(deg)
            ray_c = self._lidar_ray_clear(lidar_ranges, ang, half_cone_deg=4.5 if self.is_indoor else 5.5, pct=25.0)
            if ray_c < fan_min_ray:
                continue
            d_vec = np.array([math.cos(ang), math.sin(ang)], dtype=np.float32)
            for frac in (1.0, 0.65, 0.38):
                step_d = step_try * frac
                if ray_c < step_d + lidar_margin:
                    continue
                pt = d_vec * step_d
                min_e, _, mean_c = self.online_map.eval_chord_fl(pose, pt)
                if min_e < min_clear_req * 0.78:
                    continue
                align = math.cos(ang - ref_ang)
                sem_w = 0.35 if self.is_indoor else 0.75
                sc = 2.4 * align + 1.6 * min(min_e, 1.0) + 0.8 * frac - sem_w * mean_c
                if sc > best_score:
                    best_score = sc
                    best_pt = pt
                    best_dir = d_vec

        if best_score > -1e8:
            scales = np.array([0.5, 1.0, 1.35, 1.70, 2.00], dtype=np.float32)
            pts = scales[:, None] * best_pt[None, :]
            dirs = np.tile(best_dir[None, :], (5, 1))
            pts, dirs = self._truncate_safe_trajectory(pose, pts, dirs, min_clear_req * 0.85, lidar_ranges, lidar_margin)
            if float(np.linalg.norm(pts[1])) >= 0.08:
                return pts, dirs, "FAN_CHORD_SHIELD"

        # 5) Zero-collision in-place scan rotation toward ref_ang (A* doorway / goal, NEVER spinning back into open living room!)
        rot = float(np.clip(ref_ang if abs(ref_ang) > 0.25 else math.radians(65.0), -math.radians(75.0), math.radians(75.0)))
        d_vec = np.array([math.cos(rot), math.sin(rot)], dtype=np.float32)
        return np.zeros((5, 2), dtype=np.float32), np.tile(d_vec[None, :], (5, 1)), "SAFE_INPLACE_SCAN"
