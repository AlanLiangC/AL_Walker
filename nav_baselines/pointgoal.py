"""Public point-goal policies using CityNav RGB and a local route target."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image

from nav_baselines.classic import command, relative, route_target, track_waypoint


@dataclass(frozen=True)
class Model:
    file: str
    image_size: tuple[int, int]
    frames: int
    fps: int
    imagenet: bool = False


POINT_GOAL_MODELS = {
    "citywalker": Model("CityWalker_PG_Official/citywalker.onnx", (630, 350), 5, 5, True),
    "mbra": Model("MBRA_PG_Official/mbra.onnx", (96, 96), 6, 5, True),
    "s2e-bc": Model("S2E/s2e.onnx", (256, 256), 11, 5),
    "flowpilot": Model(
        "FlowPilot_Official/flowpilot_dst_dune_vitb14_streaming_point_goal.onnx", (384, 216), 1, 20,
    ),
}

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)[:, None, None]
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)[:, None, None]


def checkpoint_path(runtime: Path, method: str) -> Path:
    return runtime / "src" / "Navigation-Model-Zoo" / POINT_GOAL_MODELS[method].file


def control_waypoint(path):
    """Select the first predicted point at least 0.9 m away, or the end of the path."""
    if not np.isfinite(path).all():
        raise ValueError("The policy produced non-finite waypoints")
    candidates = np.flatnonzero(np.linalg.norm(path, axis=1) >= 0.9)
    return tuple(float(x) for x in path[candidates[0] if len(candidates) else -1])


class PointGoalNavigation:
    def __init__(self, method: str, runtime: Path, device: str, step_dt: float):
        use_cuda = device == "cuda" or device.startswith("cuda:")
        cuda_packages = str(runtime / "onnx-cuda")
        if use_cuda and cuda_packages not in sys.path:
            sys.path.insert(0, cuda_packages)
        import onnxruntime as ort

        self.method = method
        self.model = POINT_GOAL_MODELS[method]
        self.period = 1.0 / self.model.fps
        self.lookahead = 20.0 if method == "flowpilot" else 3.0
        if not math.isclose(self.period / step_dt, round(self.period / step_dt), abs_tol=1e-6):
            raise ValueError(f"{method} needs {self.model.fps} Hz RGB; use --ticks 1")
        self.frames = deque(maxlen=self.model.frames)
        self.positions = deque(maxlen=self.model.frames)
        self.reset_episode()

        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        if use_cuda:
            if "CUDAExecutionProvider" not in ort.get_available_providers():
                raise RuntimeError("Install the GPU runtime with scripts/install_recent_nav_baselines.sh --cuda")
            import torch  # Loads the CUDA and cuDNN libraries from the Eden environment.

            device_id = torch.device(device).index or 0
            providers.insert(0, ("CUDAExecutionProvider", {"device_id": device_id}))
        elif device != "cpu":
            raise ValueError("Point-goal policies support cpu, cuda, or cuda:N")
        self.checkpoint = checkpoint_path(runtime, method)
        self.session = ort.InferenceSession(str(self.checkpoint), sess_options=options, providers=providers)
        if device != "cpu" and "CUDAExecutionProvider" not in self.session.get_providers():
            raise RuntimeError("ONNX Runtime could not initialize the requested CUDA provider")
        self.metadata = {
            "checkpoint": str(self.checkpoint),
            "providers": self.session.get_providers(),
            "rgb_hz": self.model.fps,
            "route_lookahead_m": self.lookahead,
        }

    def reset_episode(self, **_):
        self.frames.clear()
        self.positions.clear()
        self.last_sample = -math.inf
        self.last_action = None
        self.last_prediction = None
        self.feat_buffer = np.zeros((1, 19, 2048), dtype=np.float32)
        self.buffer_mask = np.zeros((1, 19), dtype=np.float32)
        self.mode_scores = None
        self.top_candidates = None
        self.plan_speed = None

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def _image(self, rgb):
        filter_mode = Image.Resampling.BILINEAR if self.method == "flowpilot" else Image.Resampling.BICUBIC
        image = Image.fromarray(rgb).resize(self.model.image_size, filter_mode)
        frame = np.asarray(image, dtype=np.float32).transpose(2, 0, 1) / 255.0
        if self.model.imagenet:
            frame = (frame - IMAGENET_MEAN) / IMAGENET_STD
        return frame

    def _predict(self, world, goal):
        frames = np.stack(self.frames)[None]
        forward, left = goal
        bearing = math.atan2(left, forward)
        orientation = [math.cos(bearing), math.sin(bearing)]
        distance = math.hypot(forward, left)
        if self.method == "citywalker":
            ego = world.ego
            history = [relative(ego, x - ego.x, z - ego.z) for x, z in self.positions]
            # CityWalker's training input ends with the goal, in export coordinates [right, forward].
            trajectory = np.array([*history, goal], dtype=np.float32)[:, [1, 0]] * np.array([-1, 1], np.float32)
            # The ONNX polar embedding evaluates atan(0 / 0) at coincident positions.
            trajectory[np.all(trajectory == 0, axis=1), 0] = 1e-6
            output, = self.session.run(["wp_pred"], {"obs_images": frames, "trajectory": trajectory[None]})
            return output[0][:, [1, 0]] * np.array([1, -1], np.float32)
        if self.method == "mbra":
            pose = np.array([[forward / 0.8, left / 0.8, *orientation]], dtype=np.float32)
            output, = self.session.run(["waypoints"], {"obs_images": frames.reshape(1, 18, 96, 96), "goal_pose": pose})
            return output[0, :, :2] * 0.8
        if self.method == "s2e-bc":
            pose = np.array([[np.clip(distance, 0.1, 200.0) / 200.0, *orientation]], dtype=np.float32)
            output, = self.session.run(["wp_pred"], {"obs_images": frames, "goal": pose})
            return output[0, :, :2] * 0.25

        ego = world.ego
        modes, scores, self.feat_buffer, self.buffer_mask = self.session.run(
            ["modes", "probs", "feat_buffer_out", "buffer_mask_out"],
            {
                "vision": frames,
                "route_patch": np.zeros((1, 1, 80, 80), dtype=np.float32),
                "goal": np.array([[[distance, *orientation]]], dtype=np.float32),
                "ego": np.array([[[ego.speed, -ego.yaw_rate]]], dtype=np.float32),
                "action_bounds": np.array([[[0, -0.09, -0.05, 0, -0.85], [0.14, 0.09, 0.05, 2.76, 0.85]]],
                                          dtype=np.float32),
                "feat_buffer": self.feat_buffer,
                "buffer_mask": self.buffer_mask,
                "goal_mask": np.ones((1, 1), dtype=np.float32),
                "route_mask": np.zeros((1, 1), dtype=np.float32),
            },
        )
        self.mode_scores = scores[0].tolist()
        best = int(scores[0].argmax())
        top = np.argsort(scores[0])[-3:]
        self.top_candidates = [modes[0, idx, ::4, :2].tolist() for idx in top if idx != best]
        best_plan = modes[0, best]
        # Honor FlowPilot's learned speed head (plan[23, 3] = speed 1.2s ahead, per official PurePursuit)
        # so FlowPilot naturally decelerates/stops for pedestrians & sharp turns instead of forcing 0.8 m/s!
        self.plan_speed = float(np.clip(best_plan[min(23, len(best_plan) - 1), 3], 0.0, 1.15))
        return best_plan[:, :2]

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time - self.last_sample < self.period - 1e-6:
            return self.last_action
        if obs.rgb is None:
            raise RuntimeError("The point-goal policy requires native CityNav RGB")
        self.last_sample = obs.sim_time
        self.frames.append(self._image(obs.rgb))
        self.positions.append((world.ego.x, world.ego.z))
        if len(self.frames) < self.model.frames:
            self.last_action = command(world, 0.0, 0.0)
            return self.last_action
        # Fair Track-aware Point-Goal target: Track A/B receive exact legal sidewalk corner bearing
        # within the policy's native horizon (20m FlowPilot / 8m CityWalker-MBRA-S2E); Track C uses precise corner clamp!
        goal = route_target(
            world,
            lookahead=self.lookahead,
            clamp_corner=True,
            max_macro_horizon=max(self.lookahead, 8.0),
        )
        path = self._predict(world, goal)
        waypoint = control_waypoint(path)
        self.last_prediction = {"goal_m": goal, "waypoint_m": waypoint,
                                "path_m": path[::max(1, len(path) // 24)].tolist()}
        if self.mode_scores is not None:
            self.last_prediction["mode_scores"] = self.mode_scores
        if self.top_candidates:
            self.last_prediction["candidates_m"] = self.top_candidates
        if self.method == "flowpilot" and self.plan_speed is not None:
            if self.plan_speed < 0.08:
                self.last_action = command(world, 0.0, 0.0)
            else:
                self.last_action = track_waypoint(world, waypoint, limit=self.plan_speed)
        else:
            self.last_action = track_waypoint(world, waypoint)
        return self.last_action
