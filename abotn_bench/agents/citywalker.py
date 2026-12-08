"""CityWalker (CVPR 2025) baseline adapter for ABotN-PointBench & ABotN-POIBench.

Reuses the official ONNX weights already installed at:
  .eden/baselines/src/Navigation-Model-Zoo/CityWalker_PG_Official/citywalker.onnx
"""
from __future__ import annotations

from collections import deque
import sys
from typing import Any

import numpy as np
from PIL import Image

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf, obs_rgb_uint8, rf_to_fl, world_xy_to_local_fl
from abotn_bench.config import BASELINES_RUNTIME
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)[:, None, None]
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)[:, None, None]


class CityWalkerAbotnAgent(BaseAbotnAgent):
    """Official CityWalker point-goal policy wrapped for ABotN-Bench.

    Input:
      - 5 front RGB frames resized to (630, 350), ImageNet-normalized
      - 6 local positions [hist_0..hist_4, target] in [right, forward] metres
    Output:
      - 5 predicted waypoints directly in [right, forward] metres, which matches
        `PointGoalEvaluator.get_pred_poses` natively.
    """

    def __init__(
        self,
        device: str = "cuda:2",
        arrive_threshold: float = 0.5,
        step_scale: float = 1.0,
        target_clip_m: float = 0.0,
        use_arrive_head: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.device = device
        self.step_scale = float(step_scale)
        self.target_clip_m = float(target_clip_m)
        self.use_arrive_head = bool(use_arrive_head)

        use_cuda = device == "cuda" or device.startswith("cuda:")
        cuda_packages = str(BASELINES_RUNTIME / "onnx-cuda")
        if use_cuda and cuda_packages not in sys.path:
            sys.path.insert(0, cuda_packages)
        import onnxruntime as ort

        ort.set_default_logger_severity(3)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        providers: list[Any] = ["CPUExecutionProvider"]
        if use_cuda and "CUDAExecutionProvider" in ort.get_available_providers():
            import torch  # ensures CUDA/cuDNN libs are loaded
            device_id = torch.device(device).index or 0
            providers.insert(0, ("CUDAExecutionProvider", {"device_id": device_id}))

        self.checkpoint = BASELINES_RUNTIME / "src/Navigation-Model-Zoo/CityWalker_PG_Official/citywalker.onnx"
        if not self.checkpoint.is_file():
            raise FileNotFoundError(f"CityWalker ONNX checkpoint not found: {self.checkpoint}")
        self.session = ort.InferenceSession(str(self.checkpoint), sess_options=options, providers=providers)
        self._frames: deque[np.ndarray] = deque(maxlen=5)
        self._positions: deque[np.ndarray] = deque(maxlen=5)
        self.reset()

    def reset(self) -> None:
        self._frames.clear()
        self._positions.clear()
        self.last_debug = {}

    @staticmethod
    def _preprocess(img: Any) -> np.ndarray:
        rgb = obs_rgb_uint8(img)
        pil = Image.fromarray(rgb).resize((630, 350), Image.Resampling.BICUBIC)
        arr = np.asarray(pil, dtype=np.float32).transpose(2, 0, 1) / 255.0
        return (arr - IMAGENET_MEAN) / IMAGENET_STD

    def predict(self, observation: Observation) -> WaypointPrediction:
        dist = float(observation.distance_to_goal)
        frame = self._preprocess(observation.images["front"])
        pos_xy = np.asarray(observation.position[:2], dtype=np.float64).copy()

        # Pad initial 5-frame context with first observation so step 0 predicts immediately
        if len(self._frames) == 0:
            for _ in range(5):
                self._frames.append(frame)
                self._positions.append(pos_xy)
        else:
            self._frames.append(frame)
            self._positions.append(pos_xy)

        if dist <= self.arrive_threshold:
            return WaypointPrediction(
                waypoint=np.zeros((5, 2), dtype=np.float32), arrive=True, confidence=1.0
            )

        pose = np.asarray(observation.rotation, dtype=np.float64)
        hist_fl = [world_xy_to_local_fl(pose, p) for p in self._positions]
        target_fl = np.asarray(observation.target_position, dtype=np.float32).copy()
        if self.target_clip_m > 0.0:
            norm = float(np.linalg.norm(target_fl))
            if norm > self.target_clip_m:
                target_fl = target_fl * (self.target_clip_m / norm)

        traj_fl = np.stack([*hist_fl, target_fl], axis=0)  # (6, 2) [front, left]
        traj_rf = fl_to_rf(traj_fl) / max(self.step_scale, 1e-6)  # (6, 2) [right, forward]
        # Prevent ONNX polar atan(0/0) NaN at coincident points
        zero_mask = np.all(np.abs(traj_rf) < 1e-7, axis=1)
        traj_rf[zero_mask, 0] = 1e-6

        obs_batch = np.stack(list(self._frames), axis=0)[None]  # (1, 5, 3, 350, 630)
        wp_pred, arrive_pred = self.session.run(
            ["wp_pred", "arrive_pred"],
            {"obs_images": obs_batch, "trajectory": traj_rf[None].astype(np.float32)},
        )
        wp_rf = np.asarray(wp_pred[0], dtype=np.float32) * self.step_scale  # (5, 2) [right, forward]
        arrive_prob = float(1.0 / (1.0 + np.exp(-float(arrive_pred.reshape(-1)[0]))))

        if not np.isfinite(wp_rf).all():
            wp_rf = np.zeros((5, 2), dtype=np.float32)

        arrive = dist <= self.arrive_threshold or (self.use_arrive_head and arrive_prob > 0.85 and dist < 1.5)
        self.last_debug = {
            "mode": "CITYWALKER",
            "dist_m": round(dist, 3),
            "arrive_prob": round(arrive_prob, 3),
            "traj_fl": rf_to_fl(wp_rf).tolist(),
        }
        return WaypointPrediction(waypoint=wp_rf, arrive=arrive, confidence=arrive_prob)
