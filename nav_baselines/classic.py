"""Route-following and obstacle avoidance with conventional robotics controllers."""
from __future__ import annotations

import math
from pathlib import Path
import sys

import numpy as np

from nav_cap.types import ActionCommand, WorldState


ROOT = Path(__file__).resolve().parents[1]


def relative(ego, dx, dz):
    sine, cosine = math.sin(ego.yaw), math.cos(ego.yaw)
    return sine * dx - cosine * dz, -cosine * dx - sine * dz


def route_target(
    world: WorldState,
    lookahead: float = 1.8,
    *,
    clamp_corner: bool = True,
    max_macro_horizon: float | None = None,
) -> tuple[float, float]:
    """Fair Track-aware local target extraction for ALL navigation baselines.

    - Track C (`precise`): exact corner-clamped point along the reference sidewalk polyline.
    - Track A (`track-a`, Macro Point-Goal) & Track B (`track-b`, Map-Conditioned):
      NEVER feeds an illegal road-centerline anchor! Instead aims cleanly toward the active
      LEGAL sidewalk corner waypoint (`road.macro_goal_x/z`), projected to the policy's
      native horizon `max_macro_horizon` while preserving exact bearing to the legal corner.
    """
    ego = world.ego
    eval_track = getattr(world.road, "eval_track", "track-c")
    if eval_track in ("track-a", "track-b") and getattr(world.road, "macro_wp_count", 0) >= 2:
        if world.goal.checkpoints_remaining == 0 and world.goal.dist_m < max(lookahead, 3.0):
            return relative(ego, world.goal.goal_x - ego.x, world.goal.goal_z - ego.z)
        dx = float(world.road.macro_goal_x) - ego.x
        dz = float(world.road.macro_goal_z) - ego.z
        dist = math.hypot(dx, dz)
        horizon = float(max_macro_horizon) if max_macro_horizon is not None else max(float(lookahead), 6.0)
        if dist > horizon > 0.1:
            scale = horizon / dist
            dx *= scale
            dz *= scale
        return relative(ego, dx, dz)

    if world.goal.checkpoints_remaining == 0 and world.goal.dist_m < lookahead:
        return relative(ego, world.goal.goal_x - ego.x, world.goal.goal_z - ego.z)
    route = world.manifold_samples
    distance = world.road.s + lookahead
    ahead = np.searchsorted(route[:, 6], distance)
    point = route[min(ahead, len(route) - 1), :2]
    corner = (world.road.active_seg_end_x, world.road.active_seg_end_z)
    if clamp_corner and world.road.active_seg_rem_m < lookahead and math.hypot(corner[0] - ego.x, corner[1] - ego.z) > 0.25:
        point = corner
    return relative(ego, point[0] - ego.x, point[1] - ego.z)


def obstacle_points(world: WorldState, obs, *, depth: bool = True) -> np.ndarray:
    points = np.empty((0, 2))
    if obs.lidar_valid:
        rays = obs.lidar_ranges
        angles = obs.lidar_angle_min + obs.lidar_angle_step * np.arange(len(rays))
        valid = np.isfinite(rays) & (rays > 0.02) & (rays < min(7.0, 0.98 * obs.lidar_max_range))
        points = np.column_stack((
            obs.lidar_forward_offset + rays[valid] * np.cos(angles[valid]),
            -rays[valid] * np.sin(angles[valid]),
        ))
    if depth and world.depth_pts_fr is not None:
        points = np.concatenate((points, world.depth_pts_fr * [1.0, -1.0]))
    return points


def command(world: WorldState, speed: float, yaw_left: float) -> ActionCommand:
    ego = world.ego
    if not (math.isfinite(speed) and math.isfinite(yaw_left)):
        raise ValueError("Controller returned a non-finite command")
    return ActionCommand(
        throttle=float(np.clip(speed / ego.robot_max_speed, 0.0, 1.0)),
        turn=float(np.clip(-yaw_left / ego.robot_max_turn, -1.0, 1.0)),
        brake=bool(speed < 0.02),
    )


def track_waypoint(world: WorldState, point: tuple[float, float], limit: float = 0.8) -> ActionCommand:
    forward, left = point
    distance = math.hypot(forward, left)
    angle = math.atan2(left, forward)
    if distance < 0.10:
        return command(world, 0.0, 0.0)
    if abs(angle) > 0.65:
        return command(world, 0.0, 1.4 * angle)
    speed = min(limit, max(0.15, distance * 0.8))
    curvature = 2.0 * left / max(0.16, distance * distance)
    return command(world, speed, speed * curvature)


class PurePursuit:
    def act(self, world, obs):
        target = route_target(world)
        self.last_prediction = {"goal_m": target, "waypoint_m": target}
        return track_waypoint(world, target)


class DynamicWindow:
    def __init__(self, sources: Path, dt: float):
        sys.path.insert(0, str(sources / "PythonRobotics/PathPlanning/DynamicWindowApproach"))
        import dynamic_window_approach

        self.impl = dynamic_window_approach
        self.cfg = self.impl.Config()
        self.cfg.dt = dt
        self.cfg.predict_time = 1.6
        self.cfg.min_speed = 0.0
        self.cfg.max_speed = 0.8
        self.cfg.max_yaw_rate = 1.65
        self.cfg.max_accel = 1.4
        self.cfg.max_delta_yaw_rate = 4.0
        self.cfg.v_resolution = 0.08
        self.cfg.yaw_rate_resolution = 0.13
        self.cfg.to_goal_cost_gain = 1.0
        self.cfg.speed_cost_gain = 0.55
        self.cfg.obstacle_cost_gain = 0.8

    def act(self, world, obs):
        target = route_target(world)
        points = obstacle_points(world, obs)
        if not len(points):
            points = np.array([[1e6, 1e6]])
        ego = world.ego
        self.cfg.robot_radius = ego.robot_radius + 0.05
        state = [0.0, 0.0, 0.0, np.clip(ego.speed, 0, self.cfg.max_speed),
                 np.clip(-ego.yaw_rate, -self.cfg.max_yaw_rate, self.cfg.max_yaw_rate)]
        action, trajectory = self.impl.dwa_control(state, self.cfg, target, points)
        self.last_prediction = {"goal_m": target, "path_m": trajectory[:, :2].tolist()}
        if self.impl.calc_obstacle_cost(trajectory, points, self.cfg) == float("inf"):
            self.last_prediction["decision"] = "候选轨迹被障碍代价拒绝"
            return command(world, 0.0, 0.0)
        return command(world, *action)


class ModelPredictivePathIntegral:
    def __init__(self, sources: Path, dt: float, seed: int):
        sys.path.insert(0, str(sources / "pytorch_mppi/src"))
        import torch
        from pytorch_mppi import MPPI

        self.torch = torch
        self.dt = dt
        self.radius = 0.46
        self.target = torch.zeros(2)
        self.points = torch.empty(0, 2)

        def dynamics(x, u):
            theta = x[..., 2] + u[..., 1] * dt
            return torch.stack((
                x[..., 0] + u[..., 0] * theta.cos() * dt,
                x[..., 1] + u[..., 0] * theta.sin() * dt,
                theta,
            ), dim=-1)

        def cost(x, u):
            position = x[..., :2]
            value = 1.8 * (position - self.target).square().sum(dim=-1) + 0.08 * u[..., 1].square()
            if len(self.points):
                clearance = torch.cdist(position.reshape(-1, 2), self.points).amin(dim=-1).reshape(value.shape)
                value = value + 1200.0 * (clearance < self.radius) + 14.0 * (self.radius + 0.18 - clearance).clamp(min=0)
            return value

        torch.manual_seed(seed)
        self.controller = MPPI(
            dynamics, cost, 3, torch.diag(torch.tensor([0.25, 0.7])),
            num_samples=128, horizon=14, lambda_=1.0, u_min=torch.tensor([0.0, -1.65]),
            u_max=torch.tensor([0.8, 1.65]), U_init=torch.zeros(14, 2), device="cpu",
        )

    def reset_episode(self, *, seed=0, **_):
        self.torch.manual_seed(int(seed))
        self.controller.reset()

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def act(self, world, obs):
        target = route_target(world)
        self.target = self.torch.tensor(target, dtype=self.torch.float32)
        points = obstacle_points(world, obs)
        self.points = self.torch.as_tensor(points, dtype=self.torch.float32)
        self.radius = world.ego.robot_radius + 0.05
        with self.torch.no_grad():
            speed, yaw_left = self.controller.command(self.torch.zeros(3)).tolist()
        self.last_prediction = {"goal_m": target, "control": {"speed_m_s": speed, "yaw_left_rad_s": yaw_left}}
        return command(world, speed, yaw_left)


class Orca:
    def act(self, world, obs):
        import rvo2

        ego = world.ego
        radius = ego.robot_radius + 0.05
        sim = rvo2.PyRVOSimulator(obs.step_dt, 6.0, 24, 2.0, 1.25, radius, 0.8)
        ego_index = sim.addAgent((0.0, 0.0))
        sim.setAgentVelocity(ego_index, (max(0.0, ego.speed), 0.0))
        target = np.asarray(route_target(world))
        preferred = target * (min(0.8, np.linalg.norm(target)) / max(1e-4, np.linalg.norm(target)))
        sim.setAgentPrefVelocity(ego_index, tuple(preferred))

        tracked = []
        for agent in world.agents:
            if agent.dist_m > 6.0 or agent.agent_type == "STATIC_TEMP":
                continue
            position = relative(ego, agent.x - ego.x, agent.z - ego.z)
            velocity = relative(ego, agent.vx, agent.vz)
            body_radius = max(0.15, agent.radius)
            index = sim.addAgent(position, 6.0, 24, 2.0, 1.25, body_radius, 5.0, velocity)
            sim.setAgentPrefVelocity(index, velocity)
            tracked.append((np.asarray(position), body_radius))

        for point in obstacle_points(world, obs)[::2]:
            if np.linalg.norm(point) > 5.0 or any(np.linalg.norm(point - p) < r + 0.18 for p, r in tracked):
                continue
            x, y = point
            size = 0.055
            sim.addObstacle([(x-size, y-size), (x+size, y-size), (x+size, y+size), (x-size, y+size)])
        sim.processObstacles()
        sim.doStep()
        forward, left = sim.getAgentVelocity(ego_index)
        self.last_prediction = {"goal_m": target.tolist(), "control": {"preferred_m_s": preferred.tolist(),
                                "selected_m_s": [forward, left], "tracked_agents": len(tracked)}}
        norm = math.hypot(forward, left)
        if norm < 0.035:
            return command(world, 0.0, 0.0)
        angle = math.atan2(left, forward)
        return command(world, norm * max(0.0, math.cos(angle)) if abs(angle) < 0.65 else 0.0, 1.6 * angle)
