"""SocialNav (CVPR 2026, Qwen2.5-VL-SAFE-GRPO) baseline adapter for ABotN-Bench.

Reuses the official checkpoint installed at:
  .eden/baselines/checkpoints/socialnav/
  .eden/baselines/src/SocialNav/
"""
from __future__ import annotations

from collections import deque
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from PIL import Image

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf, obs_rgb_uint8, rf_to_fl, world_xy_to_local_fl
from abotn_bench.config import BASELINES_RUNTIME
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction


class SocialNavAbotnAgent(BaseAbotnAgent):
    """Official SocialNav SAFE-GRPO policy wrapped for ABotN-PointBench / POIBench.

    Note on upstream loader bug (AMAP-EAI/SocialNav Issue #10):
    The shipped `transformers/src/transformers/modeling_utils.py` re-initializes
    43 action-expert tensors (`query_action`, `query_multihead_multi_attn.*`,
    `flow_matching_model.velocity_predictor.{pos_emb,cond_pos_emb}`) AFTER
    `from_pretrained` loads the safetensors. We restore all action-expert
    weights directly from the checkpoint safetensors and verify equality.
    """

    def __init__(
        self,
        device: str = "cuda:2",
        arrive_threshold: float = 0.5,
        step_scale: float = 0.6,
        flow_steps: int = 5,
        img_long_side: int = 392,
        seed: int = 42,
        **kwargs: Any,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.device = device
        self.step_scale = float(step_scale)
        self.img_long_side = int(img_long_side)
        self.seed = int(seed)

        import json
        import torch
        from safetensors.torch import load_file

        source = BASELINES_RUNTIME / "src/SocialNav"
        for p in (str(source), str(source / "transformers/src"), str(BASELINES_RUNTIME / "socialnav-python")):
            if p not in sys.path:
                sys.path.insert(0, p)

        from transformers import AutoProcessor
        from utils.citywalker import SocialNavModel, WAYPOINT_TOKENS

        torch.manual_seed(self.seed)
        ckpt_dir = BASELINES_RUNTIME / "checkpoints/socialnav"
        if not ckpt_dir.is_dir():
            raise FileNotFoundError(f"SocialNav checkpoint directory not found: {ckpt_dir}")
        self.model = SocialNavModel(str(ckpt_dir), device=device, flow_steps=int(flow_steps))
        # Official evaluation uses the checkpoint's slow image processor (`use_fast=False`)
        self.model.processor = AutoProcessor.from_pretrained(str(ckpt_dir), use_fast=False)

        # Restore ALL action-expert weights overwritten by upstream modeling_utils.py post-load init
        self._restore_action_expert_weights(ckpt_dir, load_file, json, torch)

        self.prompt = (
            "Navigate to the target safely while respecting pedestrians. "
            f"Previous positions: {' '.join(WAYPOINT_TOKENS[:-1])}. Target: {WAYPOINT_TOKENS[-1]}."
        )
        self._temp = TemporaryDirectory(prefix="abotn-socialnav-")
        self._history: deque[tuple[np.ndarray, str]] = deque(maxlen=5)
        self._frame_idx = 0
        self.reset()

    def _restore_action_expert_weights(self, ckpt_dir: Path, load_file: Any, json_mod: Any, torch: Any) -> None:
        """Restore trained action-expert parameters from safetensors after from_pretrained."""
        prefixes = ("query_action", "query_multihead_", "flow_matching_model.", "input_wp_encoder.")
        index_path = ckpt_dir / "model.safetensors.index.json"
        if index_path.is_file():
            weight_map = json_mod.loads(index_path.read_text())["weight_map"]
            shard_to_keys: dict[str, list[str]] = {}
            for k, shard in weight_map.items():
                if k.startswith(prefixes):
                    shard_to_keys.setdefault(shard, []).append(k)
        else:
            shard_to_keys = {"model.safetensors": []}

        restored_sd: dict[str, Any] = {}
        for shard, keys in shard_to_keys.items():
            sd = load_file(str(ckpt_dir / shard), device="cpu")
            for k in (keys if keys else [kk for kk in sd if kk.startswith(prefixes)]):
                if k in sd:
                    restored_sd[k] = sd[k]

        model_sd = self.model.model.state_dict()
        restored_count = 0
        changed_count = 0
        with torch.no_grad():
            for k, src_t in restored_sd.items():
                if k not in model_sd:
                    continue
                dst_t = model_sd[k]
                src_cast = src_t.to(device=dst_t.device, dtype=dst_t.dtype)
                if not torch.equal(dst_t, src_cast):
                    changed_count += 1
                    dst_t.copy_(src_cast)
                restored_count += 1
        if restored_count < 200:
            raise RuntimeError(f"Expected >=200 action-expert tensors in {ckpt_dir}, restored {restored_count}")
        print(f">>> [SocialNav] Verified {restored_count} action-expert tensors (restored {changed_count} re-init tensors)")

    def _resize_for_socialnav(self, rgb: np.ndarray) -> Image.Image:
        """Resize preserving aspect ratio with long side ~392px, rounded to multiples of 28."""
        pil = Image.fromarray(rgb)
        w, h = pil.size
        if self.img_long_side > 0:
            scale = self.img_long_side / max(w, h)
            nw = max(28, int(round((w * scale) / 28.0)) * 28)
            nh = max(28, int(round((h * scale) / 28.0)) * 28)
            pil = pil.resize((nw, nh), Image.Resampling.BICUBIC)
        return pil

    def reset(self) -> None:
        import torch
        torch.manual_seed(self.seed)
        self._history.clear()
        self._frame_idx = 0
        self.last_debug = {}

    def close(self) -> None:
        try:
            self._temp.cleanup()
        except Exception:
            pass

    def predict(self, observation: Observation) -> WaypointPrediction:
        dist = float(observation.distance_to_goal)
        rgb = obs_rgb_uint8(observation.images["front"])
        img_path = Path(self._temp.name) / f"f_{self._frame_idx % 5}.jpg"
        self._resize_for_socialnav(rgb).save(img_path, quality=92)
        pos_xy = np.asarray(observation.position[:2], dtype=np.float64).copy()
        self._frame_idx += 1

        if len(self._history) == 0:
            for _ in range(5):
                self._history.append((pos_xy, str(img_path)))
        else:
            self._history.append((pos_xy, str(img_path)))

        if dist <= self.arrive_threshold:
            return WaypointPrediction(
                waypoint=np.zeros((5, 2), dtype=np.float32), arrive=True, confidence=1.0
            )

        pose = np.asarray(observation.rotation, dtype=np.float64)
        hist_fl = [world_xy_to_local_fl(pose, p) for p, _ in self._history]
        target_fl = np.asarray(observation.target_position, dtype=np.float32)

        # SocialNav expects 6 points [5 history + 1 target] in [right, forward] divided by step_scale
        pts_fl = np.stack([*hist_fl, target_fl], axis=0)
        pts_rf = (fl_to_rf(pts_fl) / max(self.step_scale, 1e-6)).tolist()

        coordinates, _ = self.model.infer_one(
            {
                "images": [p for _, p in self._history],
                "messages": [{"content": self.prompt}, {"input_waypoints": pts_rf}],
            }
        )
        wp_rf = np.asarray(coordinates, dtype=np.float32) * self.step_scale  # (5, 2) [right, forward]
        if not np.isfinite(wp_rf).all():
            wp_rf = np.zeros((5, 2), dtype=np.float32)

        self.last_debug = {
            "mode": "SOCIALNAV_GRPO",
            "dist_m": round(dist, 3),
            "traj_fl": rf_to_fl(wp_rf).tolist(),
        }
        return WaypointPrediction(waypoint=wp_rf, arrive=(dist <= self.arrive_threshold), confidence=1.0)
