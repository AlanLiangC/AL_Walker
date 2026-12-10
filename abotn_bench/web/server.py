"""aiohttp + WebSocket Interactive Web Studio for ABotN-Bench (PointBench & POIBench).

Provides:
  - Scene & task browser across PointBench Outdoor (15 scenes / 225 tasks),
    PointBench Indoor (16 scenes / 240 tasks), and POIBench (11 areas / 163 POIs)
  - Live 3-view 3DGS RGB (Left / Front / Right) + optional Metric Depth viewer
  - Interactive top-down occupancy map BEV with A* GT path, live trajectory,
    predicted waypoints, collision markers, arrival radius, and click-to-teleport
  - Free-camera manual WASD / map-click scene exploration
  - Live closed-loop evaluation of all ABot-N1 paper baselines (SocialNav,
    CityWalker, ViNT, NoMaD, GNM) + .eden baselines (MBRA, S2E-BC, FlowPilot) +
    CoaP (Ours) + VLM-Agent using exact official protocol & metrics
  - Side-by-side Paper vs Reproduced Leaderboard + in-browser batch eval runner
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from copy import deepcopy
from io import BytesIO
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Optional

from aiohttp import web
import cv2
import numpy as np
from PIL import Image
import requests
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from abotn_bench.agents import create_agent
from abotn_bench.agents.base import BaseAbotnAgent, obs_rgb_uint8, rf_to_fl
from abotn_bench.config import (
    DEFAULT_RENDER_URL,
    METHOD_CATALOG,
    PAPER_BENCHMARK_RESULTS,
    RESULTS_ROOT,
    SPLIT_CONFIGS,
    ensure_abotn_on_path,
    method_available,
)
from abotn_bench.eval_runner import LocalGaussianRenderer

ensure_abotn_on_path()
from abotn_evaluator.interface.poi_goal import PoiGoalObservation  # noqa: E402
from abotn_evaluator.interface.point_goal import Observation  # noqa: E402
from abotn_evaluator.memory import ShortMemory  # noqa: E402
from abotn_evaluator.poi_goal.evaluator import PoiGoalEvalConfig, PoiGoalEvaluator  # noqa: E402
from abotn_evaluator.point_goal.evaluator import PointGoalEvaluator, get_z_value  # noqa: E402
from abotn_evaluator.point_goal.metrics import INDOOR_EASY_SCENES, INDOOR_HARD_SCENES  # noqa: E402
from abotn_evaluator.render_client import CameraConfig, xyz_euler_trans_gs_colmap  # noqa: E402
from abotn_evaluator.scene import Episode, GaussianScene, Task  # noqa: E402

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _pil_to_b64_jpeg(img: Any, quality: int = 82, max_w: int = 540) -> str:
    pil = img.convert("RGB") if isinstance(img, Image.Image) else Image.fromarray(obs_rgb_uint8(img))
    if max_w > 0 and pil.width > max_w:
        nh = max(1, int(round(pil.height * (max_w / pil.width))))
        pil = pil.resize((max_w, nh), Image.Resampling.BILINEAR)
    buf = BytesIO()
    pil.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _depth_to_b64_jpeg(depth_arr: Optional[np.ndarray], max_w: int = 360) -> Optional[str]:
    if depth_arr is None:
        return None
    d = np.asarray(depth_arr, dtype=np.float32)
    if d.ndim == 3:
        d = d[..., 0]
    d = np.where(np.isfinite(d), d, 20.0)
    norm = np.clip(d / 16.0, 0.0, 1.0)
    u8 = (255.0 * (1.0 - norm)).astype(np.uint8)
    color = cv2.applyColorMap(u8, cv2.COLORMAP_TURBO)
    rgb = cv2.cvtColor(color, cv2.COLOR_BGR2RGB)
    return _pil_to_b64_jpeg(rgb, quality=80, max_w=max_w)


def _classify_task_bucket(split: str, scene_id: str, shortest_len: float) -> str:
    if split == "outdoor":
        if 5.0 <= shortest_len < 20.0:
            return "short"
        if 20.0 <= shortest_len < 35.0:
            return "medium"
        if 35.0 <= shortest_len <= 75.0:
            return "long"
        return "other"
    if split == "indoor":
        if scene_id in INDOOR_EASY_SCENES:
            return "easy"
        if scene_id in INDOOR_HARD_SCENES:
            return "hard"
        return "other"
    return "poi"


class SceneCatalogCache:
    """Loads and indexes all 3 ABotN-Bench splits once at startup for instant UI queries."""

    def __init__(self) -> None:
        self.scenes: dict[str, GaussianScene] = {}
        self.catalog_payload: dict[str, Any] = {}
        self._load_all()

    def _load_all(self) -> None:
        splits_out = {}
        for split_id, scfg in SPLIT_CONFIGS.items():
            if not Path(scfg["data_dir"]).is_dir():
                continue
            gscene = GaussianScene(local_data_path=scfg["data_dir"], local_map_path=scfg["map_dir"])
            self.scenes[split_id] = gscene
            scene_list = []
            for ep in gscene.episodes:
                tasks_out = []
                for tk in ep.tasks:
                    try:
                        path = PointGoalEvaluator._build_pointgoal_path(tk)
                        sp_len = float(PointGoalEvaluator.compute_path_length(path))
                        start = path[0]
                        end = path[-1]
                        euclid = math.hypot(end["x"] - start["x"], end["y"] - start["y"])
                    except Exception:
                        sp_len = 0.0
                        euclid = 0.0
                    bucket = _classify_task_bucket(split_id, ep.episode_id, sp_len)
                    tasks_out.append(
                        {
                            "task_id": tk.task_id,
                            "shortest_path_m": round(sp_len, 2),
                            "euclid_m": round(euclid, 2),
                            "bucket": bucket,
                            "poi_name": tk.goal_label or "",
                        }
                    )
                scene_list.append(
                    {
                        "scene_id": ep.episode_id,
                        "num_tasks": len(tasks_out),
                        "has_map": ep.has_map_data(),
                        "meter_per_pixel": round(float(ep.get_meter_per_pixel() or 0.05), 4),
                        "difficulty": (
                            "easy"
                            if ep.episode_id in INDOOR_EASY_SCENES
                            else ("hard" if ep.episode_id in INDOOR_HARD_SCENES else "")
                        ),
                        "tasks": tasks_out,
                    }
                )
            splits_out[split_id] = {
                **scfg,
                "num_scenes": len(scene_list),
                "total_tasks": sum(s["num_tasks"] for s in scene_list),
                "scenes": scene_list,
            }

        methods_out = []
        for m in METHOD_CATALOG:
            methods_out.append({**m, "available": method_available(m)})

        self.catalog_payload = {
            "splits": splits_out,
            "methods": methods_out,
            "paper_results": PAPER_BENCHMARK_RESULTS,
        }

    def get_episode_copy(self, split_id: str, scene_id: str, dilation_m: float) -> tuple[Episode, dict[str, Task]]:
        gscene = self.scenes[split_id]
        ep = gscene.get_episode_by_id(scene_id)
        if ep is None:
            raise KeyError(f"Scene {scene_id!r} not found in split {split_id!r}")
        # Deepcopy occ_map only so protocol dilation never mutates cached raw map
        ep_copy = Episode(
            episode_id=ep.episode_id,
            scene_path=ep.scene_path,
            tasks=ep.tasks,
            occ_map=ep.occ_map.copy() if ep.occ_map is not None else None,
            height_map=ep.height_map,
            meta_data=dict(ep.meta_data) if ep.meta_data is not None else None,
        )
        if dilation_m > 0:
            ep_copy.dilate_free_space_by_meter(dilation_m)
        task_map = {t.task_id: t for t in ep_copy.tasks}
        return ep_copy, task_map


class InteractiveSession:
    """Single-browser-session closed-loop ABotN-Bench runner + manual 3DGS explorer."""

    def __init__(self, cache: SceneCatalogCache, render_url: str, device: str, vlm_url: str, vlm_model: str) -> None:
        self.cache = cache
        self.render_url = render_url
        self.device = device
        self.vlm_url = vlm_url
        self.vlm_model = vlm_model

        self._agent_cache: dict[tuple[str, str], BaseAbotnAgent] = {}
        self.active_agent: Optional[BaseAbotnAgent] = None
        self.split: str = "outdoor"
        self.scene_id: str = ""
        self.task_id: str = ""
        self.method_id: str = "citywalker"
        self.max_steps: int = 100
        self.show_depth: bool = False

        self.episode: Optional[Episode] = None
        self.task: Optional[Task] = None
        self.renderer: Optional[LocalGaussianRenderer] = None
        self.short_memory: Optional[ShortMemory] = None
        self.ref_path: list[dict[str, float]] = []
        self.goal_xy: Optional[np.ndarray] = None
        self.poi_name: str = ""
        self.shortest_path_length: float = 0.0
        self.initial_distance: float = 0.0
        self.min_distance: float = 0.0
        self.trajectory: list[np.ndarray] = []
        self.cur_pose: Optional[np.ndarray] = None
        self.cur_step: int = 0
        self.done: bool = False
        self.status: str = "idle"
        self.running: bool = False

        # Collision & metrics state (matches upstream evaluators exactly)
        self.path_collision_count: int = 0
        self.collision_path_length: float = 0.0
        self.total_distance: float = 0.0
        self.collision_points: list[list[float]] = []
        self.collision_steps: list[int] = []
        self.collision_terminated: bool = False
        self.last_pred_world_xy: list[list[float]] = []
        self.last_step_ms: float = 0.0
        self.last_render_ms: float = 0.0
        self.last_agent_ms: float = 0.0
        self.last_debug: dict[str, Any] = {}
        self._poi_helper: Optional[PoiGoalEvaluator] = None

    def _get_or_create_agent(self, method_id: str, split: str) -> BaseAbotnAgent:
        scfg = SPLIT_CONFIGS[split]
        key = (method_id, split)
        if key not in self._agent_cache:
            akw: dict[str, Any] = {
                "device": self.device,
                "arrive_threshold": float(scfg["arrive_threshold"]),
            }
            if method_id == "coap":
                akw["mode"] = scfg["mode"]
            elif method_id in ("gnm", "vint", "nomad") and split == "poi":
                akw["single_goal_image"] = True
            elif method_id == "vlm-agent":
                akw["vlm_url"] = self.vlm_url
                akw["vlm_model"] = self.vlm_model
            self._agent_cache[key] = create_agent(method_id, **akw)
        return self._agent_cache[key]

    def _adjust_pose_z(self, pose: np.ndarray) -> None:
        assert self.episode is not None
        cam_h = 0.65
        if self.episode.height_map is not None and self.episode.meta_data is not None:
            z_info = (self.episode.height_map, self.episode.height_map.shape[1], self.episode.height_map.shape[0])
            gz = get_z_value(float(pose[0, 3]), float(pose[1, 3]), z_info, self.episode.meta_data, default_z=-0.1)
            if gz > 5:
                gz = 0.0
        else:
            gz = -0.1
        pose[2, 3] = gz + cam_h

    def _render_views(self, pose: np.ndarray) -> tuple[list[Image.Image], Optional[np.ndarray], float]:
        assert self.renderer is not None and self.episode is not None
        t0 = time.time()
        imgs = self.renderer.render_at_pose(pose, self.episode.episode_id)
        depth_arr = None
        if self.show_depth:
            x, y, z = pose[:3, 3]
            r, p, yaw = Rotation.from_matrix(pose[:3, :3]).as_euler("xyz", degrees=False)
            extr = xyz_euler_trans_gs_colmap(x, y, z, r, p, yaw)
            res = self.renderer._render_request(extr, self.episode.episode_id, need_depth=True)
            if isinstance(res, tuple) and len(res) >= 3:
                depth_arr = res[2]
        return imgs, depth_arr, (time.time() - t0) * 1000.0

    def load_task(
        self,
        *,
        split: str,
        scene_id: str,
        task_id: str,
        method_id: str,
        max_steps: int = 100,
        show_depth: bool = False,
        progress_cb=None,
    ) -> dict[str, Any]:
        self.running = False
        scfg = SPLIT_CONFIGS[split]
        self.split = split
        self.scene_id = scene_id
        self.task_id = task_id
        self.method_id = method_id
        self.max_steps = int(max_steps)
        self.show_depth = bool(show_depth)

        if progress_cb:
            progress_cb("加载 3DGS 场景与占用图...")
        self.episode, task_map = self.cache.get_episode_copy(split, scene_id, float(scfg["occ_dilation_meters"]))
        if task_id not in task_map:
            task_id = next(iter(task_map))
            self.task_id = task_id
        self.task = task_map[task_id]
        self.poi_name = getattr(self.task, "goal_label", "") or ""
        self.ref_path = PointGoalEvaluator._build_pointgoal_path(self.task)
        self.shortest_path_length = float(PointGoalEvaluator.compute_path_length(self.ref_path))

        self.renderer = LocalGaussianRenderer(
            render_url=self.render_url,
            camera_config=CameraConfig(),
            num_views=3,
            render_scale=float(scfg["render_scale"]),
        )
        self._poi_helper = None
        if scfg["task_type"] == "poi_goal":
            self._poi_helper = PoiGoalEvaluator.__new__(PoiGoalEvaluator)
            self._poi_helper.config = PoiGoalEvalConfig(
                render_url=self.render_url,
                arrive_threshold=float(scfg["arrive_threshold"]),
                collision_mode=str(scfg.get("collision_mode", "hard")),
                occ_dilation_meters=float(scfg["occ_dilation_meters"]),
            )

        if progress_cb:
            progress_cb(f"初始化策略 {method_id} 权重...")
        self.active_agent = self._get_or_create_agent(method_id, split)
        self.active_agent.set_task_context(episode=self.episode, task=self.task, renderer=self.renderer, split=split)

        start_pose = GaussianScene.get_gaussian_pose(self.ref_path[0])
        self._adjust_pose_z(start_pose)
        self.goal_xy = np.array([self.ref_path[-1]["x"], self.ref_path[-1]["y"]], dtype=np.float32)

        if progress_cb:
            progress_cb(f"渲染 3DGS 场景 {scene_id} 首帧 (如首次加载将自动载入显存)...")
        self.active_agent.reset()
        self.short_memory = ShortMemory(max_history_frames=20, resize_ratio=0.25)
        imgs, depth_arr, render_ms = self._render_views(start_pose)
        self.short_memory.add_frame(imgs, start_pose)

        self.cur_pose = start_pose.copy()
        self.trajectory = [start_pose.copy()]
        self.initial_distance = float(np.linalg.norm(start_pose[:2, 3] - self.goal_xy))
        self.min_distance = self.initial_distance
        self.cur_step = 0
        self.done = False
        self.status = "ready"
        self.path_collision_count = 0
        self.collision_path_length = 0.0
        self.total_distance = 0.0
        self.collision_points = []
        self.collision_steps = []
        self.collision_terminated = False
        self.last_pred_world_xy = []
        self.last_render_ms = render_ms
        self.last_agent_ms = 0.0
        self.last_step_ms = render_ms
        self.last_debug = {}
        return self._make_payload(depth_arr=depth_arr)

    def _build_observation(self) -> Observation:
        assert self.short_memory is not None and self.episode is not None and self.goal_xy is not None
        last_pose = self.short_memory.get_last_pose()
        current_imgs = self.short_memory.get_current_images()
        images = {}
        for i, name in enumerate(["left", "front", "right"]):
            images[name] = current_imgs[i] if i < len(current_imgs) else np.zeros((640, 720, 3), dtype=np.uint8)
        delta_world = self.goal_xy - last_pose[:2, 3]
        delta_local = last_pose[:2, :2].T @ delta_world
        target_position = np.array([delta_local[0], delta_local[1]], dtype=np.float32)
        heading = float(np.arctan2(last_pose[1, 0], last_pose[0, 0]))
        dist = float(np.linalg.norm(delta_world))
        pos = last_pose[:3, 3].copy()

        scfg = SPLIT_CONFIGS[self.split]
        if scfg["task_type"] == "poi_goal":
            return PoiGoalObservation(
                images=images,
                target_position=target_position,
                position=pos,
                rotation=last_pose.copy(),
                heading=heading,
                step_count=self.cur_step,
                distance_to_goal=dist,
                poi_name=self.poi_name,
                meta_data=dict(self.episode.meta_data) if self.episode.meta_data else None,
            )
        return Observation(
            images=images,
            target_position=target_position,
            position=pos,
            rotation=last_pose.copy(),
            heading=heading,
            step_count=self.cur_step,
            distance_to_goal=dist,
            goal_world=self.goal_xy,
            meta_data=dict(self.episode.meta_data) if self.episode.meta_data else None,
        )

    def step_once(self) -> dict[str, Any]:
        if self.done or self.episode is None or self.active_agent is None or self.short_memory is None or self.goal_xy is None:
            return self._make_payload()

        t_step0 = time.time()
        scfg = SPLIT_CONFIGS[self.split]
        is_poi = scfg["task_type"] == "poi_goal"
        arrive_thr = float(scfg["arrive_threshold"])
        obs = self._build_observation()

        t_a0 = time.time()
        pred = self.active_agent.predict(obs)
        self.last_agent_ms = (time.time() - t_a0) * 1000.0
        self.last_debug = dict(getattr(self.active_agent, "last_debug", {}) or {})

        pred_poses = PointGoalEvaluator.get_pred_poses(pred.waypoint, pred.directions, self.short_memory)
        for p in pred_poses:
            self._adjust_pose_z(p)
        self.last_pred_world_xy = [[float(p[0, 3]), float(p[1, 3])] for p in pred_poses]

        select_idx = min(2, len(pred_poses) - 1) if is_poi else min(1, len(pred_poses) - 1)
        arrive = bool(pred.arrive)
        for idx, p in enumerate(pred_poses):
            if float(np.linalg.norm(p[:2, 3] - self.goal_xy)) < arrive_thr:
                select_idx = idx
                arrive = True
                break
        select_pose = pred_poses[select_idx]
        prev_pose = self.cur_pose if self.cur_pose is not None else self.trajectory[-1]

        step_dist = float(GaussianScene.compute_pose_distance(prev_pose, select_pose))
        self.total_distance += step_dist
        cur_dis = float(np.linalg.norm(select_pose[:2, 3] - self.goal_xy))

        if is_poi:
            assert self._poi_helper is not None
            hit = self._poi_helper._check_poi_collision(select_pose, self.episode)
            if hit and cur_dis > arrive_thr:
                self.path_collision_count += 1
                self.collision_steps.append(self.cur_step)
                self.collision_points.append([float(select_pose[0, 3]), float(select_pose[1, 3])])
                if scfg.get("collision_mode", "hard") == "hard":
                    self.collision_terminated = True
        else:
            if GaussianScene.check_line_collision_fast(prev_pose, select_pose, self.episode, step_size_pixel=2.0):
                self.path_collision_count += 1
                self.collision_steps.append(self.cur_step)
                self.collision_points.append([float(select_pose[0, 3]), float(select_pose[1, 3])])
                self.collision_path_length += float(
                    GaussianScene.compute_line_collision_length(prev_pose, select_pose, self.episode, sample_step_meter=0.05)
                )

        imgs, depth_arr, render_ms = self._render_views(select_pose)
        self.last_render_ms = render_ms
        self.short_memory.add_frame(imgs, select_pose)
        self.cur_pose = select_pose.copy()
        self.trajectory.append(select_pose.copy())
        self.min_distance = min(self.min_distance, cur_dis)
        self.cur_step += 1

        if arrive or self.cur_step >= self.max_steps or self.collision_terminated:
            self.done = True
            self.running = False
            if self.collision_terminated:
                self.status = "collision"
            elif cur_dis <= arrive_thr:
                self.status = "success"
            else:
                self.status = "max_steps" if self.cur_step >= self.max_steps else "stopped"
        else:
            self.status = "running" if self.running else "paused"

        self.last_step_ms = (time.time() - t_step0) * 1000.0
        return self._make_payload(depth_arr=depth_arr)

    def manual_move(self, *, dx_fwd: float = 0.0, dy_left: float = 0.0, dyaw_deg: float = 0.0) -> dict[str, Any]:
        """Free-camera exploration in the loaded 3DGS scene."""
        if self.cur_pose is None or self.episode is None or self.short_memory is None:
            return {"type": "error", "message": "请先加载一个场景"}
        self.running = False
        pose = self.cur_pose.copy()
        cur_yaw = math.atan2(pose[1, 0], pose[0, 0])
        new_yaw = cur_yaw + math.radians(dyaw_deg)
        delta_world = pose[:2, :2] @ np.array([dx_fwd, dy_left], dtype=np.float64)
        pose[0, 3] += delta_world[0]
        pose[1, 3] += delta_world[1]
        pose[:3, :3] = Rotation.from_euler("xyz", [0.0, 0.0, new_yaw], degrees=False).as_matrix()
        self._adjust_pose_z(pose)
        return self._apply_explore_pose(pose)

    def teleport(self, *, x: float, y: float, yaw: Optional[float] = None) -> dict[str, Any]:
        if self.cur_pose is None or self.episode is None or self.short_memory is None:
            return {"type": "error", "message": "请先加载一个场景"}
        self.running = False
        pose = self.cur_pose.copy()
        if yaw is None:
            yaw = math.atan2(pose[1, 0], pose[0, 0])
        pose[0, 3] = float(x)
        pose[1, 3] = float(y)
        pose[:3, :3] = Rotation.from_euler("xyz", [0.0, 0.0, float(yaw)], degrees=False).as_matrix()
        self._adjust_pose_z(pose)
        return self._apply_explore_pose(pose)

    def _apply_explore_pose(self, pose: np.ndarray) -> dict[str, Any]:
        assert self.short_memory is not None and self.goal_xy is not None
        imgs, depth_arr, render_ms = self._render_views(pose)
        self.short_memory.add_frame(imgs, pose)
        self.cur_pose = pose.copy()
        self.trajectory.append(pose.copy())
        self.last_render_ms = render_ms
        self.last_step_ms = render_ms
        self.status = "explore"
        return self._make_payload(depth_arr=depth_arr)

    def _compute_live_metrics(self) -> dict[str, Any]:
        scfg = SPLIT_CONFIGS[self.split]
        is_poi = scfg["task_type"] == "poi_goal"
        arrive_thr = float(scfg["arrive_threshold"])
        coll_thr = int(scfg["collision_threshold"])
        cur_dis = float(np.linalg.norm(self.cur_pose[:2, 3] - self.goal_xy)) if (self.cur_pose is not None and self.goal_xy is not None) else 0.0
        travel_len = float(PointGoalEvaluator.compute_path_length(self.trajectory))
        raw_success = (cur_dis <= arrive_thr) and (not self.collision_terminated)

        if is_poi:
            sr_official = raw_success
            spl_official = float(
                PoiGoalEvaluator.compute_poi_spl(sr_official, travel_len, self.shortest_path_length, arrive_thr)
            )
            tcr = (self.cur_step - self.path_collision_count) / max(self.cur_step, 1) if self.cur_step > 0 else 1.0
            dcr = 1.0 if not self.collision_terminated else 0.0
        else:
            sr_official = raw_success and (self.path_collision_count < coll_thr)
            spl_official = float(
                PointGoalEvaluator.compute_spl(sr_official, travel_len, self.shortest_path_length)
            )
            tcr = ((self.cur_step - self.path_collision_count) / self.cur_step) if (sr_official and self.cur_step > 0) else 0.0
            dcr = (
                ((self.total_distance - self.collision_path_length) / self.total_distance)
                if (sr_official and self.total_distance > 0)
                else 0.0
            )

        return {
            "step": self.cur_step,
            "max_steps": self.max_steps,
            "distance_to_goal": round(cur_dis, 3),
            "initial_distance": round(self.initial_distance, 3),
            "min_distance": round(self.min_distance, 3),
            "travel_length": round(travel_len, 3),
            "shortest_path_length": round(self.shortest_path_length, 3),
            "collisions": self.path_collision_count,
            "collision_threshold": coll_thr,
            "collision_path_length": round(self.collision_path_length, 3),
            "arrive_threshold": arrive_thr,
            "raw_success": bool(raw_success),
            "sr_official": bool(sr_official),
            "sr_label": scfg["primary_sr_label"],
            "spl_official": round(spl_official, 4),
            "tcr_new": round(tcr, 4),
            "dcr_new": round(dcr, 4),
            "step_ms": round(self.last_step_ms, 1),
            "render_ms": round(self.last_render_ms, 1),
            "agent_ms": round(self.last_agent_ms, 1),
        }

    def _make_payload(self, depth_arr: Optional[np.ndarray] = None) -> dict[str, Any]:
        imgs_out: dict[str, str] = {}
        if self.short_memory is not None:
            cur_imgs = self.short_memory.get_current_images()
            for i, name in enumerate(["left", "front", "right"]):
                if i < len(cur_imgs):
                    imgs_out[name] = _pil_to_b64_jpeg(cur_imgs[i], quality=82, max_w=540 if name == "front" else 360)

        depth_b64 = _depth_to_b64_jpeg(depth_arr) if self.show_depth else None
        if depth_b64 is None and self.show_depth and self.method_id == "coap":
            d_front = getattr(self.active_agent, "_last_depth_front", None)
            depth_b64 = _depth_to_b64_jpeg(d_front)

        ego_xy = [float(self.cur_pose[0, 3]), float(self.cur_pose[1, 3])] if self.cur_pose is not None else [0.0, 0.0]
        ego_yaw = float(math.atan2(self.cur_pose[1, 0], self.cur_pose[0, 0])) if self.cur_pose is not None else 0.0
        traj_xy = [[float(p[0, 3]), float(p[1, 3])] for p in self.trajectory]
        ref_xy = [[float(p["x"]), float(p["y"])] for p in self.ref_path]

        return {
            "type": "frame",
            "split": self.split,
            "scene_id": self.scene_id,
            "task_id": self.task_id,
            "method_id": self.method_id,
            "poi_name": self.poi_name,
            "status": self.status,
            "done": self.done,
            "running": self.running,
            "images": imgs_out,
            "depth_front": depth_b64,
            "ego": {"x": ego_xy[0], "y": ego_xy[1], "yaw": ego_yaw},
            "goal": [float(self.goal_xy[0]), float(self.goal_xy[1])] if self.goal_xy is not None else None,
            "ref_path": ref_xy,
            "trajectory": traj_xy,
            "pred_waypoints": self.last_pred_world_xy,
            "collision_points": self.collision_points,
            "meta_data": self.episode.meta_data if self.episode is not None else None,
            "metrics": self._compute_live_metrics(),
            "debug": self.last_debug,
        }


def collect_saved_results() -> list[dict[str, Any]]:
    """Scan .eden/results/abotn_bench/ for completed evaluation runs."""
    out = []
    if not RESULTS_ROOT.is_dir():
        return out
    for comp_file in sorted(RESULTS_ROOT.rglob("paper_comparison.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(comp_file.read_text(encoding="utf-8"))
            comp = data.get("comparison") or {}
            repro = comp.get("reproduced") or {}
            if not repro or repro.get("count", 0) <= 0:
                continue
            out.append(
                {
                    "run_name": comp_file.parent.name,
                    "path": str(comp_file.parent),
                    "split": data.get("split", ""),
                    "method": data.get("method", ""),
                    "version": data.get("version"),
                    "wall_seconds": data.get("wall_seconds", 0.0),
                    "reproduced": repro,
                    "paper": comp.get("paper"),
                    "delta": comp.get("delta") or {},
                    "mtime": int(comp_file.stat().st_mtime),
                }
            )
        except Exception:
            continue
    return out


class BatchEvalManager:
    """Allows launching background official-protocol batch evaluations from Web Studio."""

    def __init__(self, render_url: str, device: str) -> None:
        self.render_url = render_url
        self.device = device
        self.proc: Optional[subprocess.Popen] = None
        self.job_info: dict[str, Any] = {"running": False}
        self.log_tail: list[str] = []

    def start(self, split: str, method: str, max_tasks: Optional[int] = None, scenes: Optional[list[str]] = None) -> dict[str, Any]:
        if self.proc is not None and self.proc.poll() is None:
            return {"ok": False, "error": "已有批量评测任务在运行中"}
        ts = time.strftime("%Y%m%d_%H%M%S")
        tag = f"{method}_web_{ts}"
        out_dir = RESULTS_ROOT / split / tag
        cmd = [
            sys.executable,
            "-m",
            "abotn_bench.eval_runner",
            "--split",
            split,
            "--method",
            method,
            "--render-url",
            self.render_url,
            "--device",
            self.device,
            "--output-dir",
            str(out_dir),
        ]
        if max_tasks:
            cmd += ["--max-tasks", str(int(max_tasks))]
        if scenes:
            cmd += ["--scenes", *scenes]
        env = os.environ.copy()
        env["NO_PROXY"] = (env.get("NO_PROXY", "") + ",localhost,127.0.0.1,::1").lstrip(",")
        log_path = out_dir / "batch.log"
        out_dir.mkdir(parents=True, exist_ok=True)
        fh = open(log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env=env)
        self.job_info = {
            "running": True,
            "pid": self.proc.pid,
            "split": split,
            "method": method,
            "max_tasks": max_tasks,
            "output_dir": str(out_dir),
            "log_path": str(log_path),
            "started_at": time.time(),
        }
        return {"ok": True, "job": self.job_info}

    def status(self) -> dict[str, Any]:
        if self.proc is None:
            return {"running": False}
        rc = self.proc.poll()
        running = rc is None
        tail = ""
        lp = self.job_info.get("log_path")
        if lp and Path(lp).is_file():
            lines = Path(lp).read_text(encoding="utf-8", errors="ignore").splitlines()
            tail = "\n".join(lines[-20:])
        # Count completed result.json files
        done_tasks = 0
        od = self.job_info.get("output_dir")
        if od and Path(od).is_dir():
            done_tasks = sum(1 for _ in Path(od).rglob("result.json"))
        return {
            **self.job_info,
            "running": running,
            "returncode": rc,
            "done_tasks": done_tasks,
            "elapsed_s": round(time.time() - float(self.job_info.get("started_at", time.time())), 1),
            "log_tail": tail,
        }

    def stop(self) -> dict[str, Any]:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            return {"ok": True}
        return {"ok": False, "error": "没有运行中的批量评测"}


def create_app(render_url: str, device: str, vlm_url: str, vlm_model: str) -> web.Application:
    cache = SceneCatalogCache()
    batch_mgr = BatchEvalManager(render_url=render_url, device=device)

    app = web.Application()

    async def index(_request: web.Request) -> web.Response:
        html_path = STATIC_DIR / "index.html"
        return web.Response(
            text=html_path.read_text(encoding="utf-8"),
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    async def api_status(_request: web.Request) -> web.Response:
        sess = requests.Session()
        sess.trust_env = False
        render_ok = False
        render_info: dict[str, Any] = {}
        base_url = render_url.rsplit("/", 1)[0]
        try:
            r = sess.get(f"{base_url}/status", timeout=2.0)
            if r.status_code == 200:
                render_ok = True
                render_info = r.json()
        except Exception:
            pass
        vlm_ok = False
        try:
            rv = sess.get(f"{vlm_url.rstrip('/')}/models", timeout=1.5)
            vlm_ok = rv.status_code == 200
        except Exception:
            pass
        return web.json_response(
            {
                "render_online": render_ok,
                "render_url": render_url,
                "render_info": render_info,
                "vlm_online": vlm_ok,
                "vlm_url": vlm_url,
                "vlm_model": vlm_model,
                "device": device,
                "splits_loaded": list(cache.scenes.keys()),
            }
        )

    async def api_catalog(_request: web.Request) -> web.Response:
        return web.json_response(cache.catalog_payload)

    async def api_results(_request: web.Request) -> web.Response:
        return web.json_response(
            {
                "paper": PAPER_BENCHMARK_RESULTS,
                "reproduced": collect_saved_results(),
            }
        )

    async def api_map(request: web.Request) -> web.Response:
        split_id = request.match_info["split"]
        scene_id = request.match_info["scene_id"]
        if split_id not in cache.scenes:
            return web.Response(status=404, text="Split not found")
        ep = cache.scenes[split_id].get_episode_by_id(scene_id)
        if ep is None or ep.occ_map is None:
            return web.Response(status=404, text="Map not found")

        # Create clean dark-themed styled RGB map showing raw obstacles vs dilated walkable buffer
        raw_gray = ep.occ_map if ep.occ_map.ndim == 2 else cv2.cvtColor(ep.occ_map, cv2.COLOR_BGR2GRAY)
        raw_free = raw_gray >= 128

        ep_dil = Episode(
            episode_id=ep.episode_id,
            scene_path=ep.scene_path,
            occ_map=raw_gray.copy(),
            meta_data=ep.meta_data,
        )
        dil_m = float(SPLIT_CONFIGS[split_id]["occ_dilation_meters"])
        if dil_m > 0:
            ep_dil.dilate_free_space_by_meter(dil_m)
        dil_free = ep_dil.occ_map >= 128

        h, w = raw_gray.shape[:2]
        rgb = np.zeros((h, w, 3), dtype=np.uint8)
        rgb[:, :] = (12, 20, 38)           # Obstacle / non-walkable (deep navy)
        rgb[dil_free] = (30, 52, 82)       # Protocol-dilated tolerance margin (slate)
        rgb[raw_free] = (46, 78, 118)      # Strictly walkable sidewalk/corridor (clean blue-slate)

        # Downscale huge maps for fast Web Canvas rendering while keeping exact aspect ratio
        max_dim = 1280
        scale = min(1.0, max_dim / max(h, w))
        if scale < 1.0:
            rgb = cv2.resize(rgb, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

        pil = Image.fromarray(rgb)
        buf = BytesIO()
        pil.save(buf, format="PNG")
        return web.Response(body=buf.getvalue(), content_type="image/png", headers={"Cache-Control": "public, max-age=300"})

    async def api_batch_start(request: web.Request) -> web.Response:
        body = await request.json()
        res = batch_mgr.start(
            split=body.get("split", "outdoor"),
            method=body.get("method", "citywalker"),
            max_tasks=body.get("max_tasks"),
            scenes=body.get("scenes"),
        )
        return web.json_response(res)

    async def api_batch_status(_request: web.Request) -> web.Response:
        return web.json_response(batch_mgr.status())

    async def api_batch_stop(_request: web.Request) -> web.Response:
        return web.json_response(batch_mgr.stop())

    async def ws_handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=32 * 1024 * 1024)
        await ws.prepare(request)

        session = InteractiveSession(
            cache=cache,
            render_url=render_url,
            device=device,
            vlm_url=vlm_url,
            vlm_model=vlm_model,
        )
        run_task: Optional[asyncio.Task] = None
        lock = asyncio.Lock()

        async def send_json(obj: dict[str, Any]) -> None:
            if not ws.closed:
                await ws.send_json(obj)

        async def auto_loop() -> None:
            try:
                while session.running and not session.done and not ws.closed:
                    async with lock:
                        if not session.running or session.done:
                            break
                        payload = await asyncio.to_thread(session.step_once)
                    await send_json(payload)
                    await asyncio.sleep(0.01)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                session.running = False
                await send_json({"type": "error", "message": f"闭环推理异常: {exc}"})

        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                cmd = data.get("cmd", "")

                if cmd == "load":
                    session.running = False
                    if run_task and not run_task.done():
                        run_task.cancel()
                    loop = asyncio.get_running_loop()

                    def _progress(stage: str) -> None:
                        asyncio.run_coroutine_threadsafe(
                            send_json({"type": "loading", "stage": stage}), loop
                        )

                    try:
                        async with lock:
                            payload = await asyncio.to_thread(
                                session.load_task,
                                split=data.get("split", "outdoor"),
                                scene_id=data.get("scene_id", ""),
                                task_id=data.get("task_id", ""),
                                method_id=data.get("method", "citywalker"),
                                max_steps=int(data.get("max_steps", 100)),
                                show_depth=bool(data.get("show_depth", False)),
                                progress_cb=_progress,
                            )
                        await send_json(payload)
                        if data.get("auto_start"):
                            session.running = True
                            run_task = asyncio.create_task(auto_loop())
                    except Exception as exc:
                        await send_json({"type": "error", "message": f"加载失败: {exc}"})

                elif cmd == "start":
                    if session.episode is None:
                        await send_json({"type": "error", "message": "请先加载场景与任务"})
                    elif not session.done:
                        session.running = True
                        if run_task is None or run_task.done():
                            run_task = asyncio.create_task(auto_loop())

                elif cmd == "pause":
                    session.running = False
                    await send_json({"type": "status", "status": "paused", "running": False})

                elif cmd == "step":
                    session.running = False
                    try:
                        async with lock:
                            payload = await asyncio.to_thread(session.step_once)
                        await send_json(payload)
                    except Exception as exc:
                        await send_json({"type": "error", "message": f"单步执行异常: {exc}"})

                elif cmd == "set_depth":
                    session.show_depth = bool(data.get("show_depth", False))
                    if session.cur_pose is not None:
                        async with lock:
                            _, depth_arr, _ = await asyncio.to_thread(session._render_views, session.cur_pose)
                            payload = session._make_payload(depth_arr=depth_arr)
                        await send_json(payload)

                elif cmd == "explore_move":
                    session.running = False
                    try:
                        async with lock:
                            payload = await asyncio.to_thread(
                                session.manual_move,
                                dx_fwd=float(data.get("dx_fwd", 0.0)),
                                dy_left=float(data.get("dy_left", 0.0)),
                                dyaw_deg=float(data.get("dyaw_deg", 0.0)),
                            )
                        await send_json(payload)
                    except Exception as exc:
                        await send_json({"type": "error", "message": f"自由漫游异常: {exc}"})

                elif cmd == "teleport":
                    session.running = False
                    try:
                        async with lock:
                            payload = await asyncio.to_thread(
                                session.teleport,
                                x=float(data["x"]),
                                y=float(data["y"]),
                                yaw=data.get("yaw"),
                            )
                        await send_json(payload)
                    except Exception as exc:
                        await send_json({"type": "error", "message": f"传送异常: {exc}"})
        finally:
            session.running = False
            if run_task and not run_task.done():
                run_task.cancel()
        return ws

    app.router.add_get("/", index)
    app.router.add_get("/api/status", api_status)
    app.router.add_get("/api/catalog", api_catalog)
    app.router.add_get("/api/results", api_results)
    app.router.add_get("/api/map/{split}/{scene_id}", api_map)
    app.router.add_post("/api/batch_eval", api_batch_start)
    app.router.add_get("/api/batch_eval/status", api_batch_status)
    app.router.add_post("/api/batch_eval/stop", api_batch_stop)
    app.router.add_get("/ws", ws_handler)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="ABotN-Bench Interactive Web Studio")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8792)
    parser.add_argument("--render-url", default=DEFAULT_RENDER_URL)
    parser.add_argument("--device", default=os.environ.get("ABOTN_BASELINE_DEVICE", "cuda:2"))
    parser.add_argument("--vlm-url", default=os.environ.get("COAP_VLM_URL", "http://127.0.0.1:8878/v1"))
    parser.add_argument("--vlm-model", default=os.environ.get("COAP_VLM_MODEL", "gpt-roam-qwen"))
    args = parser.parse_args()

    app = create_app(
        render_url=args.render_url,
        device=args.device,
        vlm_url=args.vlm_url,
        vlm_model=args.vlm_model,
    )
    print(f"[ABotN-Bench Studio] Listening on http://{args.host}:{args.port} (render={args.render_url}, device={args.device})")
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
