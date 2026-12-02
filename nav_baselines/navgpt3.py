"""Run NavGPT-3's public VLA on the CityNav front camera."""
import math
import random
import sys

import numpy as np
from PIL import Image

from nav_baselines.classic import track_waypoint
from nav_baselines.pointgoal import control_waypoint


def route_instruction(route):
    segments = np.diff(route, axis=0)
    segments = segments[np.linalg.norm(segments, axis=1) > 0.1]
    if not len(segments):
        return "Proceed carefully to the end of the sidewalk and stop."
    parts = [f"Follow the marked pedestrian route for about {np.linalg.norm(segments[0]):.0f} metres."]
    for previous, segment in zip(segments, segments[1:]):
        cross = previous[0] * segment[1] - previous[1] * segment[0]
        angle = math.degrees(math.atan2(-cross, np.dot(previous, segment)))
        if abs(angle) > 25:
            parts.append("Turn left." if angle > 0 else "Turn right.")
        parts.append(f"Continue for about {np.linalg.norm(segment):.0f} metres.")
    return " ".join([*parts, "Stop at the end of the route."])


class NavGPTNavigation:
    def __init__(self, runtime, device, seed, instruction):
        import torch

        sys.path[:0] = [str(runtime / "navgpt3-python"), str(runtime / "src/NavGPT-3")]
        from navgpt.vla.agent import NavGPTVLA

        path = runtime / "checkpoints/navgpt3"
        with torch.cuda.device(device):
            self.model = NavGPTVLA(str(path), view_num=1, frame_cache="on_demand")
        self.metadata = {"checkpoint": str(path), "device": str(self.model.model.device), "rgb_hz": 1,
                         "camera_views": 1, "waypoint_scale": "habitat_nav"}
        self.reset_episode(seed=seed, instruction=instruction)

    def reset_episode(self, *, seed, instruction, **_):
        import torch

        random.seed(seed)
        torch.manual_seed(seed)
        self.model.reset()
        self.instruction = instruction
        self.last_prediction = None
        self.last_sample = -math.inf
        self.action = None
        self.metadata["instruction"] = instruction

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time - self.last_sample < 1.0 - 1e-6:
            return self.action
        self.last_sample = obs.sim_time
        image = Image.fromarray(obs.rgb).resize((400, 400), Image.Resampling.BILINEAR)
        trajectory = np.asarray(self.model.act([image], self.instruction))
        # Habitat maps its lateral component to +X (right).
        path = trajectory[:, :2] * [1.0, -1.0]
        waypoint = control_waypoint(path)
        self.last_prediction = {"waypoint_m": waypoint, "path_m": path.tolist()}
        self.action = track_waypoint(world, waypoint)
        return self.action
