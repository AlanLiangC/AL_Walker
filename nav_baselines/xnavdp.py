"""Run the upstream X-NavDP RGB-D policy on CityNav's Go2 or G1."""
from __future__ import annotations

import math
from pathlib import Path
import sys

import numpy as np

from nav_baselines.classic import route_target, track_waypoint
from nav_baselines.pointgoal import control_waypoint


NAVDP_CHECKPOINT = "x-navdp_posttrain.ckpt"
NAVDP_FPS = 5
EMBODIMENTS = {"go2": 2, "g1": 1}


class XNavDP:
    def __init__(self, runtime: Path, device: str, seed: int, robot: str, obs):
        import torch

        if obs.rgb is None or obs.depth is None:
            raise ValueError("X-NavDP requires native RGB and aligned metric depth")
        source = str(runtime / "src/NavDP/baselines/x-navdp/eval/src")
        if source not in sys.path:
            sys.path.insert(0, source)
        from policy_agent import NavDP_Agent

        # The renderer uses a common centered projection for color and depth.
        height, width = obs.rgb.shape[:2]
        focal = width / (2.0 * math.tan(math.radians(obs.rgb_fov_deg) / 2.0))
        intrinsic = np.array([[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1]])
        torch.manual_seed(seed)
        np.random.seed(seed)
        checkpoint = runtime / "checkpoints" / NAVDP_CHECKPOINT
        self.agent = NavDP_Agent(
            intrinsic, navi_model=str(checkpoint), device=device, embodiment=EMBODIMENTS[robot],
        )
        # The upstream agent passes device positionally into the network's channels argument.
        # The parameters move to the requested device, but the tensor factories use these fields.
        self.agent.navi_former.device = device
        self.agent.navi_former.rgbd_encoder.device = device
        # Disable upstream CPU matplotlib debug-panel rendering (~400ms/step wasted on unused trajectory_mask)
        self.agent.project_trajectory_2d = lambda images, *_a, **_kw: np.zeros((len(images), 1, 1, 3), dtype=np.uint8)
        self.agent._trajectory_debug_panel = lambda *_a, **_kw: np.zeros((1, 1, 1, 3), dtype=np.uint8)
        self.metadata = {
            "checkpoint": str(checkpoint),
            "device": device,
            "rgb_hz": NAVDP_FPS,
            "route_lookahead_m": 3.0,
            "embodiment": robot,
        }
        self.reset_episode(seed=seed)

    def reset_episode(self, *, seed=0, **_):
        import torch

        torch.manual_seed(seed)
        np.random.seed(seed)
        self.agent.reset(1)
        self.last_sample = -math.inf
        self.last_action = self.last_prediction = None

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time - self.last_sample < 1 / NAVDP_FPS - 1e-6:
            return self.last_action
        if obs.rgb is None or obs.depth is None:
            raise RuntimeError("X-NavDP lost the synchronized RGB-D observation")
        self.last_sample = obs.sim_time
        ego = world.ego
        # Fair Track-aware Point-Goal target: Track A/B aim at legal sidewalk corner (up to 8m horizon);
        # Track C uses 3.0m precise reference lookahead.
        goal = route_target(world, lookahead=3.0, max_macro_horizon=8.0)
        # Map CityNav XZ/yaw to a right-handed x-forward, y-left frame for the upstream agent.
        position = np.array([[-ego.z, -ego.x, ego.y]])
        rotation = np.array([[0.0, 0.0, math.sin(-ego.yaw / 2.0), math.cos(-ego.yaw / 2.0)]])
        # Tight synchronous stepping already holds the world while the policy predicts.
        self.agent._waypoint_direction_sleep_pending = False
        trajectory, candidates, scores, _ = self.agent.step_pointgoal_with_guidance(
            np.array([[*goal, 0.0]], dtype=np.float32), obs.rgb[None], obs.depth[None, :, :, None].copy(),
            position, rotation,
        )
        waypoint = control_waypoint(trajectory[0, :, :2])
        top = np.argsort(scores[0])[-3:]
        self.last_prediction = {"goal_m": goal, "waypoint_m": waypoint,
                                "path_m": trajectory[0, :, :2].tolist(),
                                "candidates_m": candidates[0, top, :, :2].tolist(),
                                "mode_scores": scores[0].tolist()}
        self.last_action = track_waypoint(world, waypoint)
        return self.last_action
