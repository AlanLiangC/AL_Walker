"""Extra point-goal baselines (MBRA, S2E-BC, FlowPilot) reusing .eden/baselines ONNX models."""
from __future__ import annotations

from collections import deque
import math
import sys
from typing import Any

import numpy as np
from PIL import Image

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf, obs_rgb_uint8
from abotn_bench.config import BASELINES_RUNTIME
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)[:, None, None]
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)[:, None, None]

EXTRA_MODELS = {
    "mbra": ("src/Navigation-Model-Zoo/MBRA_PG_Official/mbra.onnx", (96, 96), 6, True),
    "s2e-bc": ("src/Navigation-Model-Zoo/S2E/s2e.onnx", (256, 256), 11, False),
    "flowpilot": ("src/Navigation-Model-Zoo/FlowPilot_Official/flowpilot_dst_dune_vitb14_streaming_point_goal.onnx", (384, 216), 1, False),
}


class ExtraPointGoalAbotnAgent(BaseAbotnAgent):
    """Wraps MBRA, S2E-BC, or FlowPilot ONNX models from .eden/baselines for ABotN-Bench."""

    def __init__(
        self,
        method: str = "mbra",
        device: str = "cuda:2",
        arrive_threshold: float = 0.5,
        **kwargs: Any,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.method = method.lower()
        if self.method not in EXTRA_MODELS:
            raise ValueError(f"Unsupported extra pointgoal method: {method}")
        rel_ckpt, self.img_size, self.n_frames, self.imagenet = EXTRA_MODELS[self.method]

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
            import torch
            device_id = torch.device(device).index or 0
            providers.insert(0, ("CUDAExecutionProvider", {"device_id": device_id}))

        self.checkpoint = BASELINES_RUNTIME / rel_ckpt
        if not self.checkpoint.is_file():
            raise FileNotFoundError(f"{self.method} checkpoint not found: {self.checkpoint}")
        self.session = ort.InferenceSession(str(self.checkpoint), sess_options=options, providers=providers)
        self._frames: deque[np.ndarray] = deque(maxlen=self.n_frames)
        self.reset()

    def reset(self) -> None:
        self._frames.clear()
        self._feat_buffer = np.zeros((1, 19, 2048), dtype=np.float32)
        self._buffer_mask = np.zeros((1, 19), dtype=np.float32)
        self.last_debug = {}

    def _preprocess(self, img: Any) -> np.ndarray:
        rgb = obs_rgb_uint8(img)
        mode = Image.Resampling.BILINEAR if self.method == "flowpilot" else Image.Resampling.BICUBIC
        arr = np.asarray(Image.fromarray(rgb).resize(self.img_size, mode), dtype=np.float32).transpose(2, 0, 1) / 255.0
        if self.imagenet:
            arr = (arr - IMAGENET_MEAN) / IMAGENET_STD
        return arr

    def predict(self, observation: Observation) -> WaypointPrediction:
        dist = float(observation.distance_to_goal)
        frame = self._preprocess(observation.images["front"])
        if len(self._frames) == 0:
            for _ in range(self.n_frames):
                self._frames.append(frame)
        else:
            self._frames.append(frame)

        if dist <= self.arrive_threshold:
            return WaypointPrediction(
                waypoint=np.zeros((5, 2), dtype=np.float32), arrive=True, confidence=1.0
            )

        fwd, left = float(observation.target_position[0]), float(observation.target_position[1])
        bearing = math.atan2(left, fwd)
        cos_b, sin_b = math.cos(bearing), math.sin(bearing)
        frames = np.stack(list(self._frames), axis=0)[None]

        if self.method == "mbra":
            pose = np.array([[fwd / 0.8, left / 0.8, cos_b, sin_b]], dtype=np.float32)
            out, = self.session.run(
                ["waypoints"],
                {"obs_images": frames.reshape(1, 18, 96, 96), "goal_pose": pose},
            )
            path_fl = np.asarray(out[0, :, :2], dtype=np.float32) * 0.8
        elif self.method == "s2e-bc":
            pose = np.array([[np.clip(dist, 0.1, 200.0) / 200.0, cos_b, sin_b]], dtype=np.float32)
            out, = self.session.run(["wp_pred"], {"obs_images": frames, "goal": pose})
            path_fl = np.asarray(out[0, :, :2], dtype=np.float32) * 0.25
        else:
            modes, scores, self._feat_buffer, self._buffer_mask = self.session.run(
                ["modes", "probs", "feat_buffer_out", "buffer_mask_out"],
                {
                    "vision": frames,
                    "route_patch": np.zeros((1, 1, 80, 80), dtype=np.float32),
                    "goal": np.array([[[dist, cos_b, sin_b]]], dtype=np.float32),
                    "ego": np.array([[[0.8, 0.0]]], dtype=np.float32),
                    "action_bounds": np.array(
                        [[[0, -0.09, -0.05, 0, -0.85], [0.14, 0.09, 0.05, 2.76, 0.85]]],
                        dtype=np.float32,
                    ),
                    "feat_buffer": self._feat_buffer,
                    "buffer_mask": self._buffer_mask,
                    "goal_mask": np.ones((1, 1), dtype=np.float32),
                    "route_mask": np.zeros((1, 1), dtype=np.float32),
                },
            )
            best = int(np.argmax(scores[0]))
            plan = np.asarray(modes[0, best, :, :2], dtype=np.float32)
            # Sample 5 points along the 1.5s-2.5s horizon
            idxs = np.linspace(4, min(len(plan) - 1, 24), 5, dtype=int)
            path_fl = plan[idxs]

        # Clamp per-step jump if needed & convert [front, left] -> [right, forward]
        if len(path_fl) < 5:
            path_fl = np.pad(path_fl, ((0, 5 - len(path_fl)), (0, 0)), mode="edge")
        wp_rf = fl_to_rf(path_fl[:5])
        if not np.isfinite(wp_rf).all():
            wp_rf = np.zeros((5, 2), dtype=np.float32)

        self.last_debug = {
            "mode": self.method.upper(),
            "dist_m": round(dist, 3),
            "traj_fl": path_fl[:5].tolist(),
        }
        return WaypointPrediction(waypoint=wp_rf, arrive=(dist <= self.arrive_threshold), confidence=1.0)
