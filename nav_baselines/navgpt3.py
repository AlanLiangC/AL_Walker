"""Run NavGPT-3's public VLA on the CityNav front camera."""
import math
import random
import sys

import numpy as np
from PIL import Image

from nav_baselines.classic import track_waypoint
from nav_baselines.pointgoal import control_waypoint


def route_instruction(route, *, macro_waypoints=None, eval_track: str = "track-c"):
    src = macro_waypoints if (eval_track in ("track-a", "track-b") and macro_waypoints is not None and len(macro_waypoints) >= 2) else route
    raw = np.diff(src, axis=0)
    raw = raw[np.linalg.norm(raw, axis=1) > 0.5]
    if not len(raw):
        return "Proceed along the sidewalk to the destination and stop."
    # Merge consecutive nearly-collinear sub-segments into clean human street-level legs
    legs = [raw[0].copy()]
    for seg in raw[1:]:
        prev = legs[-1]
        cross = prev[0] * seg[1] - prev[1] * seg[0]
        angle = math.degrees(math.atan2(-cross, float(np.dot(prev, seg))))
        if abs(angle) <= 25:
            legs[-1] = prev + seg
        else:
            legs.append(seg.copy())
    round5 = lambda m: max(5, int(round(m / 5.0) * 5))
    parts = [f"Head straight along the street corridor for about {round5(float(np.linalg.norm(legs[0])))} metres."]
    for prev, seg in zip(legs, legs[1:]):
        cross = prev[0] * seg[1] - prev[1] * seg[0]
        angle = math.degrees(math.atan2(-cross, float(np.dot(prev, seg))))
        turn_word = "Turn left at the intersection" if angle > 0 else "Turn right at the intersection"
        parts.append(f"{turn_word} and continue for about {round5(float(np.linalg.norm(seg)))} metres.")
    parts.append("Stay on walkable sidewalks, use marked crosswalks to cross roads, yield to pedestrians, and stop at the destination.")
    return " ".join(parts)


class NavGPTNavigation:
    def __init__(self, runtime, device, seed, instruction):
        import torch

        sys.path[:0] = [str(runtime / "navgpt3-python"), str(runtime / "src/NavGPT-3")]
        from navgpt.vla.agent import NavGPTVLA

        path = runtime / "checkpoints/navgpt3"
        with torch.cuda.device(device):
            self.model = NavGPTVLA(str(path), view_num=1, frame_cache="precompute")
        self.metadata = {"checkpoint": str(path), "device": str(self.model.model.device), "rgb_hz": 1,
                         "camera_views": 1, "waypoint_scale": "habitat_nav"}
        self.reset_episode(seed=seed, instruction=instruction)

    def reset_episode(self, *, seed=0, instruction="", **_):
        import torch

        random.seed(seed)
        torch.manual_seed(seed)
        self.model.reset()
        self.instruction = instruction
        self.last_prediction = None
        self.last_sample = -math.inf
        self.action = None
        self.metadata["instruction"] = instruction

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time - self.last_sample < 1.0 - 1e-6:
            return self.action
        self.last_sample = obs.sim_time
        image = Image.fromarray(obs.rgb).resize((400, 400), Image.Resampling.BILINEAR)
        trajectory = np.asarray(self.model.act([image], self.instruction))
        # Upstream NavGPT-3 navigation.py maps local_position = [-wp_y, 0, -wp_x] in Habitat [+right, +up, -fwd],
        # meaning NavGPTVLA outputs [x_forward, y_left] directly (DO NOT negate y!).
        path = trajectory[:, :2]
        waypoint = control_waypoint(path)
        self.last_prediction = {"waypoint_m": waypoint, "path_m": path.tolist()}
        self.action = track_waypoint(world, waypoint)
        return self.action
