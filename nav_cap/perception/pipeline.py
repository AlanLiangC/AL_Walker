"""Unified pure-sensor PerceptionPipeline orchestrating all Layer 1 skills."""
from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from nav_cap.perception.dynamic_tracker import DynamicTrackerSkill
from nav_cap.perception.local_manifold import LocalManifoldSkill
from nav_cap.perception.open_vocab_vision import OpenVocabVisionSkill
from nav_cap.perception.rare_vlm_oracle import RareVlmOracleSkill
from nav_cap.perception.state_estimator import StateEstimatorSkill
from nav_cap.perception.traffic_semantic import TrafficSemanticSkill
from nav_cap.types import ActionCommand, RawSensorBundle, WorldState


class PerceptionPipeline:
    """Reconstructs structured WorldState strictly from raw physical sensors."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        perc_cfg = cfg.get("perception", {})
        shield_cfg = cfg.get("shield", {})
        vlm_cfg = cfg.get("rare_vlm", {})
        vision_cfg = cfg.get("open_vocab_vision", {})

        self.state_estimator = StateEstimatorSkill(perc_cfg)
        self.manifold_skill = LocalManifoldSkill(perc_cfg)
        self.vision_skill = OpenVocabVisionSkill(vision_cfg)
        self.tracker_skill = DynamicTrackerSkill(perc_cfg)
        self.traffic_skill = TrafficSemanticSkill(shield_cfg)
        self.vlm_oracle = RareVlmOracleSkill(vlm_cfg)

    def reset(self) -> None:
        self.state_estimator.reset()
        self.manifold_skill.reset()
        self.vision_skill.reset()
        self.tracker_skill.reset()
        self.traffic_skill.reset()
        self.vlm_oracle.reset()

    @staticmethod
    def _extract_depth_obstacle_pts_fr(obs: RawSensorBundle) -> np.ndarray | None:
        """Project 3D Metric Depth (144x256) mid-body band to horizontal [fwd, right] obstacle points."""
        if obs.depth is None or obs.depth.size == 0:
            return None
        d = obs.depth
        h, w = d.shape[:2]
        # Rows 32%..54% sit strictly above the flat/sloped sidewalk ground plane (camera height 0.66m)
        # while reliably catching pedestrian torsos, vehicles, poles, walls, and barriers
        band = d[int(h * 0.32) : int(h * 0.54), :]
        # Downsample horizontally into 48 clean angular columns
        n_cols = 48
        edges = np.linspace(0, w, n_cols + 1, dtype=int)
        fov_rad = math.radians(obs.rgb_fov_deg)
        half_tan = math.tan(fov_rad * 0.5)
        pts = []
        for i in range(n_cols):
            patch = band[:, edges[i] : edges[i + 1]]
            valid = patch[np.isfinite(patch) & (patch > 0.20) & (patch < 6.5)]
            if valid.size < 6:
                continue
            # 12th percentile rejects single-pixel noise while catching thin poles & legs
            z_cam = float(np.percentile(valid, 12))
            u_norm = ((edges[i] + edges[i + 1]) * 0.5 / w - 0.5) * 2.0  # -1 left .. +1 right
            right = z_cam * u_norm * half_tan
            fwd = z_cam + 0.25  # camera mounted ~0.25m forward of robot center
            pts.append((fwd, right))
        if not pts:
            return None
        return np.asarray(pts, dtype=np.float32)

    def process(
        self,
        obs: RawSensorBundle,
        *,
        last_action: ActionCommand | None = None,
        intentionally_waiting: bool = False,
        blocking_vlm: bool = False,
    ) -> WorldState:
        t0 = time.perf_counter()
        ego = self.state_estimator.update(
            obs, last_action=last_action, intentionally_waiting=intentionally_waiting
        )
        road, goal, manifold = self.manifold_skill.update(ego, obs)
        visual_dets = self.vision_skill.update(ego, obs)
        agents, groups = self.tracker_skill.update(
            ego, road, obs, self.manifold_skill, visual_detections=visual_dets
        )
        # Update pure-sensor observed motor-vehicle lane memory (identifies live roadways vs sidewalks)
        self.manifold_skill.record_vehicle_observations(obs.sim_time, agents)
        veh_ahead_m, veh_side = self.manifold_skill.query_vehicle_lane(ego, road)
        road.veh_lane_ahead_m = veh_ahead_m
        road.veh_lane_side = veh_side
        depth_pts_fr = self._extract_depth_obstacle_pts_fr(obs)

        # First run fast L1+L2 (Open-Vocab Vision + CV + LiDAR) traffic semantics, then check rare L3 VLM gate
        traffic = self.traffic_skill.update(
            ego, road, agents, obs, vlm_fact=None, visual_detections=visual_dets
        )
        vlm_fact = self.vlm_oracle.maybe_query(ego, road, traffic, obs, blocking=blocking_vlm)
        if vlm_fact is not None:
            traffic = self.traffic_skill.update(
                ego, road, agents, obs, vlm_fact=vlm_fact, visual_detections=visual_dets
            )

        ox, oz = self.manifold_skill.origin_world
        perc_ms = (time.perf_counter() - t0) * 1000.0
        return WorldState(
            sim_time=obs.sim_time,
            step_dt=obs.step_dt,
            ego=ego,
            road=road,
            traffic=traffic,
            goal=goal,
            agents=agents,
            groups=groups,
            manifold_samples=manifold,
            sdf_grid=self.manifold_skill._sdf_grid,
            sdf_grad_x=self.manifold_skill._sdf_gx,
            sdf_grad_z=self.manifold_skill._sdf_gz,
            sdf_origin_x=ox,
            sdf_origin_z=oz,
            sdf_res_m=self.manifold_skill.grid_res_m,
            raw_lidar_valid=obs.lidar_valid,
            raw_lidar_ranges=obs.lidar_ranges,
            raw_lidar_angle_min=obs.lidar_angle_min,
            raw_lidar_angle_step=obs.lidar_angle_step,
            raw_lidar_max_range=obs.lidar_max_range,
            depth_pts_fr=depth_pts_fr,
            visual_detections=visual_dets,
            vlm_fact=vlm_fact,
            diagnostics={
                "perception_ms": round(perc_ms, 3),
                "vision": self.vision_skill.stats(),
                "vlm": self.vlm_oracle.stats(),
                "water_hazard_ahead": bool(self.traffic_skill.last_water_hazard),
            },
        )
