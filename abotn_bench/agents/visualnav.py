"""GNM, ViNT, and NoMaD (visualnav-transformer) adapters for ABotN-Bench.

Reuses the official checkpoints installed at:
  .eden/baselines/checkpoints/{gnm,vint,nomad}.pth
  .eden/baselines/src/visualnav-transformer/
  .eden/baselines/src/diffusion_policy/

Supports standard topological subgoal-image evaluation along the task trajectory
(rendered on-the-fly from the 3DGS server via `set_task_context`) as well as
single-goal-image mode (e.g., POI entrance image for POIBench).
"""
from __future__ import annotations

from collections import deque
import math
import sys
from typing import Any

import numpy as np
from PIL import Image
import yaml

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf, obs_rgb_uint8
from abotn_bench.config import BASELINES_RUNTIME, ensure_abotn_on_path

ensure_abotn_on_path()
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction  # noqa: E402
from abotn_evaluator.point_goal.evaluator import PointGoalEvaluator  # noqa: E402
from abotn_evaluator.scene import GaussianScene  # noqa: E402


class VisualNavAbotnAgent(BaseAbotnAgent):
    """Official GNM / ViNT / NoMaD ImageGoal & Topological Memory baseline for ABotN-Bench."""

    def __init__(
        self,
        method: str = "vint",
        device: str = "cuda:2",
        arrive_threshold: float = 0.5,
        subgoal_spacing_m: float = 2.0,
        action_scale: float = 0.30,
        window_radius: int = 2,
        advance_dist_thresh: float = 3.2,
        single_goal_image: bool = False,
        use_oracle_stop: bool = True,
        visual_stop_dist: float = 1.8,
        seed: int = 0,
        **kwargs: Any,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.method = method.lower()
        if self.method not in ("gnm", "vint", "nomad"):
            raise ValueError(f"Unsupported visualnav method: {method}")
        self.device_str = device
        self.subgoal_spacing_m = float(subgoal_spacing_m)
        self.action_scale = float(action_scale)
        self.window_radius = int(window_radius)
        self.advance_dist_thresh = float(advance_dist_thresh)
        self.single_goal_image = bool(single_goal_image)
        self.use_oracle_stop = bool(use_oracle_stop)
        self.visual_stop_dist = float(visual_stop_dist)
        self.seed = int(seed)

        import torch
        from torchvision.transforms import Normalize, ToTensor

        self.torch = torch
        source = BASELINES_RUNTIME / "src/visualnav-transformer/train"
        for p in (str(source), str(BASELINES_RUNTIME / "src/diffusion_policy"), str(BASELINES_RUNTIME / "python")):
            if p not in sys.path:
                sys.path.insert(0, p)

        checkpoint = BASELINES_RUNTIME / "checkpoints" / f"{self.method}.pth"
        if not checkpoint.is_file():
            raise FileNotFoundError(f"Expected {self.method} checkpoint at {checkpoint}")

        self.config = yaml.safe_load((source / "config" / f"{self.method}.yaml").read_text())
        self.device = torch.device(device)
        self.generator = torch.Generator(device=self.device).manual_seed(self.seed)
        self.normalize = Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
        self.to_tensor = ToTensor()
        self._context: deque[Any] = deque(maxlen=int(self.config["context_size"]) + 1)
        self._goals: list[Any] = []
        self._nearest = 0
        self._load_model(checkpoint, source)
        self.reset()

    def _load_model(self, checkpoint, source) -> None:
        torch = self.torch
        cfg = self.config
        if self.method != "nomad":
            payload = torch.load(checkpoint, map_location="cpu", weights_only=False)
            model = payload["model"] if isinstance(payload, dict) else payload
            model = getattr(model, "module", model)
            if self.method == "vint":
                from vint_train.models.vint.vint import ViNT
                rebuilt = ViNT(
                    context_size=cfg["context_size"],
                    len_traj_pred=cfg["len_traj_pred"],
                    learn_angle=cfg["learn_angle"],
                    obs_encoder=cfg["obs_encoder"],
                    obs_encoding_size=cfg["obs_encoding_size"],
                    late_fusion=cfg["late_fusion"],
                    mha_num_attention_heads=cfg["mha_num_attention_heads"],
                    mha_num_attention_layers=cfg["mha_num_attention_layers"],
                    mha_ff_dim_factor=cfg["mha_ff_dim_factor"],
                )
                rebuilt.load_state_dict(model.state_dict())
                model = rebuilt
            self.model = model.to(self.device).eval()
            return

        from diffusers.schedulers.scheduling_ddpm import DDPMScheduler
        from diffusion_policy.model.diffusion.conditional_unet1d import ConditionalUnet1D
        from vint_train.models.nomad.nomad import DenseNetwork, NoMaD
        from vint_train.models.nomad.nomad_vint import NoMaD_ViNT, replace_bn_with_gn

        encoder = NoMaD_ViNT(
            obs_encoding_size=cfg["encoding_size"],
            context_size=cfg["context_size"],
            mha_num_attention_heads=cfg["mha_num_attention_heads"],
            mha_num_attention_layers=cfg["mha_num_attention_layers"],
            mha_ff_dim_factor=cfg["mha_ff_dim_factor"],
        )
        self.model = NoMaD(
            vision_encoder=replace_bn_with_gn(encoder),
            noise_pred_net=ConditionalUnet1D(
                input_dim=2,
                global_cond_dim=cfg["encoding_size"],
                down_dims=cfg["down_dims"],
                cond_predict_scale=cfg["cond_predict_scale"],
            ),
            dist_pred_net=DenseNetwork(embedding_dim=cfg["encoding_size"]),
        )
        self.model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True))
        self.model.to(self.device).eval()
        self.scheduler = DDPMScheduler(
            num_train_timesteps=cfg["num_diffusion_iters"],
            beta_schedule="squaredcos_cap_v2",
            clip_sample=True,
            prediction_type="epsilon",
        )
        action_stats = yaml.safe_load((source / "vint_train/data/data_config.yaml").read_text())["action_stats"]
        self.delta_min = torch.tensor(action_stats["min"], device=self.device)
        self.delta_max = torch.tensor(action_stats["max"], device=self.device)

    def _encode_image(self, rgb_or_pil: Any) -> Any:
        pil = rgb_or_pil.convert("RGB") if isinstance(rgb_or_pil, Image.Image) else Image.fromarray(obs_rgb_uint8(rgb_or_pil))
        size = tuple(self.config["image_size"])
        return self.normalize(self.to_tensor(pil.resize(size, Image.Resampling.BICUBIC))).to(self.device)

    def reset(self) -> None:
        self.generator = self.torch.Generator(device=self.device).manual_seed(self.seed)
        self._context.clear()
        self._nearest = 0
        self.last_debug = {}
        self._prepare_topological_goals()

    def _prepare_topological_goals(self) -> None:
        """Render topological subgoal images along the task's reference path (front view only)."""
        self._goals = []
        episode = self._task_context.get("episode")
        task = self._task_context.get("task")
        renderer = self._task_context.get("renderer")
        if episode is None or task is None or renderer is None:
            return
        try:
            ref_path = PointGoalEvaluator._build_pointgoal_path(task)
        except Exception:
            return
        if not ref_path:
            return

        if self.single_goal_image or len(ref_path) == 1:
            selected = [ref_path[-1]]
        else:
            selected = []
            acc = 0.0
            last_pt = ref_path[0]
            for pt in ref_path[1:-1]:
                d = math.hypot(pt["x"] - last_pt["x"], pt["y"] - last_pt["y"])
                acc += d
                if acc >= self.subgoal_spacing_m:
                    selected.append(pt)
                    acc = 0.0
                last_pt = pt
            selected.append(ref_path[-1])
            # Cap subgoals to keep setup crisp while preserving coverage
            if len(selected) > 24:
                idxs = np.linspace(0, len(selected) - 1, 24, dtype=int)
                selected = [selected[i] for i in idxs]

        # Render front view only for each subgoal pose
        from abotn_evaluator.render_client import GaussianRenderer, xyz_euler_trans_gs_colmap
        from scipy.spatial.transform import Rotation

        scene_id = episode.episode_id
        cam_h = getattr(getattr(renderer, "camera_config", None), "extrinsic_height", 0.65)
        for pt in selected:
            pose = GaussianScene.get_gaussian_pose(pt)
            if episode.height_map is not None and episode.meta_data is not None:
                from abotn_evaluator.point_goal.evaluator import get_z_value
                z_info = (episode.height_map, episode.height_map.shape[1], episode.height_map.shape[0])
                gz = get_z_value(pose[0, 3], pose[1, 3], z_info, episode.meta_data, default_z=-0.1)
                if gz > 5:
                    gz = 0.0
            else:
                gz = -0.1
            pose[2, 3] = gz + cam_h
            x, y, z = pose[:3, 3]
            roll, pitch, yaw = Rotation.from_matrix(pose[:3, :3]).as_euler("xyz", degrees=False)
            extr = xyz_euler_trans_gs_colmap(x, y, z, roll, pitch, yaw)
            img = renderer._render_request(extr, scene_id, need_depth=False)
            if img is not None:
                self._goals.append(self._encode_image(img))

    def predict(self, observation: Observation) -> WaypointPrediction:
        dist = float(observation.distance_to_goal)
        frame_t = self._encode_image(observation.images["front"])
        if len(self._context) == 0:
            while len(self._context) < self._context.maxlen:
                self._context.append(frame_t)
        else:
            self._context.append(frame_t)

        if self.use_oracle_stop and dist <= self.arrive_threshold:
            return WaypointPrediction(
                waypoint=np.zeros((5, 2), dtype=np.float32), arrive=True, confidence=1.0
            )

        if not self._goals:
            # Fallback if called without task context: use current image as self-goal
            self._goals = [frame_t]

        torch = self.torch
        stack = torch.cat(tuple(self._context), dim=0).unsqueeze(0)
        lo = max(0, self._nearest - self.window_radius)
        hi = min(len(self._goals), self._nearest + self.window_radius + 1)
        goals = torch.stack(self._goals[lo:hi], dim=0)
        frames = stack.expand(len(goals), -1, -1, -1)

        with torch.inference_mode():
            if self.method == "nomad":
                cond = self.model(
                    "vision_encoder",
                    obs_img=frames,
                    goal_img=goals,
                    input_goal_mask=torch.zeros(len(goals), dtype=torch.long, device=self.device),
                )
                distances = self.model("dist_pred_net", obsgoal_cond=cond).reshape(-1)
                closest = int(distances.argmin().item())
                target = min(closest + int(distances[closest].item() < self.advance_dist_thresh), len(goals) - 1)
                self._nearest = lo + target

                sample = torch.randn(
                    (1, int(self.config["len_traj_pred"]), 2),
                    device=self.device,
                    generator=self.generator,
                )
                self.scheduler.set_timesteps(int(self.config["num_diffusion_iters"]), device=self.device)
                for ts in self.scheduler.timesteps:
                    noise = self.model(
                        "noise_pred_net",
                        sample=sample,
                        timestep=ts,
                        global_cond=cond[target : target + 1],
                    )
                    sample = self.scheduler.step(noise, ts, sample, generator=self.generator).prev_sample
                delta = (sample + 1.0) * 0.5 * (self.delta_max - self.delta_min) + self.delta_min
                path_fl = delta.cumsum(dim=1)[0, :, :2].cpu().numpy().astype(np.float32)
            else:
                distances, paths = self.model(frames, goals)
                distances = distances.reshape(-1)
                closest = int(distances.argmin().item())
                target = min(closest + int(distances[closest].item() < self.advance_dist_thresh), len(goals) - 1)
                self._nearest = lo + target
                path_fl = paths[target, :, :2].cpu().numpy().astype(np.float32)

        if self.config.get("normalize", True):
            path_fl = path_fl * self.action_scale

        # GNM/ViNT/NoMaD output [forward, left] -> convert to evaluator [right, forward]
        wp_rf = fl_to_rf(path_fl[:5])
        if not np.isfinite(wp_rf).all():
            wp_rf = np.zeros((5, 2), dtype=np.float32)

        min_topo_d = float(distances.min().item())
        arrive_flag = (dist <= self.arrive_threshold) if self.use_oracle_stop else (
            self._nearest == len(self._goals) - 1 and min_topo_d <= self.visual_stop_dist
        )
        self.last_debug = {
            "mode": f"{self.method.upper()}_TOPO",
            "dist_m": round(dist, 3),
            "subgoal_idx": f"{self._nearest + 1}/{len(self._goals)}",
            "min_topo_dist": round(min_topo_d, 2),
            "traj_fl": path_fl[:5].tolist(),
        }
        return WaypointPrediction(waypoint=wp_rf, arrive=arrive_flag, confidence=1.0)
