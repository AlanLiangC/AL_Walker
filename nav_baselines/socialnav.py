"""CityNav adapter for the released SocialNav SAFE-GRPO policy."""
from collections import deque
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from nav_baselines.classic import command, relative, route_target, track_waypoint
from nav_baselines.pointgoal import control_waypoint


class SocialNavigation:
    def __init__(self, runtime, device, seed):
        import torch

        source = runtime / "src/SocialNav"
        sys.path[:0] = [str(runtime / "socialnav-python"), str(source / "transformers/src"), str(source)]
        from utils.citywalker import SocialNavModel, WAYPOINT_TOKENS

        torch.manual_seed(seed)
        path = runtime / "checkpoints/socialnav"
        self.model = SocialNavModel(str(path), device=device)
        self.prompt = (
            "Navigate to the target safely while respecting pedestrians. "
            f"Previous positions: {' '.join(WAYPOINT_TOKENS[:-1])}. Target: {WAYPOINT_TOKENS[-1]}."
        )
        self.temp = TemporaryDirectory(prefix="citynav-socialnav-")
        self.history = deque(maxlen=5)
        self.step_scale = 0.8
        self.metadata = {"checkpoint": str(path), "device": device, "rgb_hz": 1,
                         "route_lookahead_m": 3.0, "step_scale_m": self.step_scale}
        self.reset_episode(seed=seed)

    def reset_episode(self, *, seed=0, **_):
        import torch

        torch.manual_seed(seed)
        self.history.clear()
        self.frame_index = 0
        self.last_sample = -math.inf
        self.action = self.last_prediction = None

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def close(self):
        self.temp.cleanup()

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time - self.last_sample < 1.0 - 1e-6:
            return self.action
        self.last_sample = obs.sim_time
        ego = world.ego
        image = Path(self.temp.name) / f"{self.frame_index % 5}.png"
        Image.fromarray(obs.rgb).resize((630, 350), Image.Resampling.BICUBIC).save(image)
        self.history.append((ego.x, ego.z, str(image)))
        self.frame_index += 1
        if len(self.history) < 5:
            self.action = command(world, 0.0, 0.0)
            return self.action

        goal = route_target(world, lookahead=3.0, max_macro_horizon=8.0)
        positions = [relative(ego, x - ego.x, z - ego.z) for x, z, _ in self.history]
        # The released CityWalker evaluation uses [right, forward] and step-length units.
        points = [[-left / self.step_scale, ahead / self.step_scale] for ahead, left in (*positions, goal)]
        coordinates, _ = self.model.infer_one({
            "images": [frame for _, _, frame in self.history],
            "messages": [{"content": self.prompt}, {"input_waypoints": points}],
        })
        path = coordinates[:, [1, 0]] * np.array([self.step_scale, -self.step_scale])
        waypoint = control_waypoint(path)
        self.last_prediction = {"goal_m": goal, "waypoint_m": waypoint, "path_m": path.tolist()}
        self.action = track_waypoint(world, waypoint)
        return self.action
