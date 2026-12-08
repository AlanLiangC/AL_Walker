"""Base classes and coordinate helpers for ABotN-Bench agents."""
from __future__ import annotations

from typing import Any, Optional

import numpy as np
from PIL import Image

from abotn_bench.config import ensure_abotn_on_path

ensure_abotn_on_path()
from abotn_evaluator.interface.point_goal import (  # noqa: E402
    BasePointGoalAgent,
    Observation,
    WaypointPrediction,
)


def fl_to_rf(pts: np.ndarray) -> np.ndarray:
    """Convert agent-local `[front, left]` -> evaluator `get_pred_poses` input `[right, forward]`.

    Verified directly against `PointGoalEvaluator.get_pred_poses`:
      wp[:, 0] *= -1; wp[:, [0, 1]] = wp[:, [1, 0]]
      => [right, forward] -> [-right, forward] -> [forward, -right] = [forward, left]
      which multiplies `cur_pose[:3, :3]` (col0=forward, col1=left).
    """
    arr = np.asarray(pts, dtype=np.float32)
    single = arr.ndim == 1
    if single:
        arr = arr[None, :]
    out = np.empty_like(arr, dtype=np.float32)
    out[:, 0] = -arr[:, 1]  # right = -left
    out[:, 1] = arr[:, 0]   # forward = front
    return out[0] if single else out


def rf_to_fl(pts: np.ndarray) -> np.ndarray:
    """Convert `[right, forward]` -> agent-local `[front, left]`."""
    arr = np.asarray(pts, dtype=np.float32)
    single = arr.ndim == 1
    if single:
        arr = arr[None, :]
    out = np.empty_like(arr, dtype=np.float32)
    out[:, 0] = arr[:, 1]   # front = forward
    out[:, 1] = -arr[:, 0]  # left = -right
    return out[0] if single else out


def obs_rgb_uint8(img: Any) -> np.ndarray:
    """Normalize PIL.Image or ndarray observation image to (H, W, 3) uint8 RGB."""
    if isinstance(img, Image.Image):
        return np.asarray(img.convert("RGB"), dtype=np.uint8)
    arr = np.asarray(img)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    return arr


def world_xy_to_local_fl(pose_4x4: np.ndarray, world_xy: np.ndarray) -> np.ndarray:
    """Project a world XY point into `pose_4x4`'s local `[front, left]` frame."""
    delta = np.asarray(world_xy[:2], dtype=np.float64) - pose_4x4[:2, 3]
    local = pose_4x4[:2, :2].T @ delta
    return np.array([float(local[0]), float(local[1])], dtype=np.float32)


class BaseAbotnAgent(BasePointGoalAgent):
    """Extended agent interface supporting task context injection and live debug telemetry."""

    def __init__(self, arrive_threshold: float = 0.5, **kwargs: Any) -> None:
        self.arrive_threshold = float(arrive_threshold)
        self.last_debug: dict[str, Any] = {}
        self._task_context: dict[str, Any] = {}

    def set_task_context(
        self,
        *,
        episode: Any = None,
        task: Any = None,
        renderer: Any = None,
        split: str = "outdoor",
    ) -> None:
        """Optional hook called before episode rollout (used by ImageGoal / Depth-aware agents)."""
        self._task_context = {
            "episode": episode,
            "task": task,
            "renderer": renderer,
            "split": split,
        }

    def close(self) -> None:
        """Optional cleanup hook."""
        pass
