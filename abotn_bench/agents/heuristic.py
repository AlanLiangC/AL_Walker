"""Diagnostic geometric and random baselines for ABotN-Bench coordinate & pipeline verification."""
from __future__ import annotations

import numpy as np

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction


class DirectGoalAgent(BaseAbotnAgent):
    """Pure geometric straight-to-goal baseline (verifies exact coordinate alignment)."""

    def __init__(
        self,
        step_size: float = 0.8,
        arrive_threshold: float = 0.5,
        **kwargs,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.step_size = float(step_size)

    def reset(self) -> None:
        self.last_debug = {}

    def predict(self, observation: Observation) -> WaypointPrediction:
        target_fl = np.asarray(observation.target_position, dtype=np.float32)
        dist = float(observation.distance_to_goal)
        if dist <= self.arrive_threshold:
            wp_rf = np.zeros((2, 2), dtype=np.float32)
            self.last_debug = {"mode": "ARRIVED", "dist_m": dist}
            return WaypointPrediction(waypoint=wp_rf, arrive=True, confidence=1.0)

        norm = float(np.linalg.norm(target_fl))
        direction_fl = target_fl / max(norm, 1e-6)
        # Emit 5 evenly spaced waypoints so both PointGoal (idx=1) and PoiGoal (idx=2) step cleanly
        steps = np.array([0.4, 0.8, 1.2, 1.6, 2.0], dtype=np.float32) * (self.step_size / 0.8)
        steps = np.minimum(steps, max(dist, 0.05))
        traj_fl = direction_fl[None, :] * steps[:, None]
        traj_rf = fl_to_rf(traj_fl)
        self.last_debug = {
            "mode": "DIRECT_GOAL",
            "dist_m": round(dist, 3),
            "target_fl": [round(float(target_fl[0]), 2), round(float(target_fl[1]), 2)],
            "traj_fl": traj_fl.tolist(),
        }
        return WaypointPrediction(waypoint=traj_rf, arrive=False, confidence=1.0)


class FixedRandomAgent(BaseAbotnAgent):
    """Noisy goal-directed random baseline using verified `[right, forward]` output coordinates."""

    def __init__(
        self,
        step_size: float = 0.8,
        noise_std: float = 0.35,
        arrive_threshold: float = 0.5,
        seed: int = 0,
        **kwargs,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.step_size = float(step_size)
        self.noise_std = float(noise_std)
        self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)

    def reset(self) -> None:
        self.rng = np.random.default_rng(self.seed)
        self.last_debug = {}

    def predict(self, observation: Observation) -> WaypointPrediction:
        target_fl = np.asarray(observation.target_position, dtype=np.float32)
        dist = float(observation.distance_to_goal)
        if dist <= self.arrive_threshold:
            return WaypointPrediction(
                waypoint=np.zeros((2, 2), dtype=np.float32), arrive=True, confidence=1.0
            )
        norm = float(np.linalg.norm(target_fl))
        direction_fl = target_fl / max(norm, 1e-6)
        noisy = direction_fl + self.rng.normal(0.0, self.noise_std, size=2).astype(np.float32)
        noisy /= max(float(np.linalg.norm(noisy)), 1e-6)
        steps = np.array([0.4, 0.8, 1.2, 1.6, 2.0], dtype=np.float32) * (self.step_size / 0.8)
        steps = np.minimum(steps, max(dist, 0.05))
        traj_fl = noisy[None, :] * steps[:, None]
        traj_rf = fl_to_rf(traj_fl)
        self.last_debug = {"mode": "RANDOM_NOISY", "dist_m": round(dist, 3), "traj_fl": traj_fl.tolist()}
        return WaypointPrediction(waypoint=traj_rf, arrive=False, confidence=0.5)
