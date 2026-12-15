"""Near-field traversability from the shared v36 segmenter and metric depth."""
from __future__ import annotations

import math

import cv2
import numpy as np

from nav_cap.perception.online_semantic_map import (
    MapillaryVistasSegmenter, SEM_CROSSWALK, SEM_CURB, SEM_NATURE, SEM_ROAD, SEM_WALKABLE,
)
from nav_cap.types import EgoState, GroundRiskMap, RawSensorBundle, RoadGeometry


def _project_surface(sem: np.ndarray, depth: np.ndarray, fov_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    h, w = depth.shape
    # Project lower-image terrain into the forward/sideways plane. The camera
    # looks level and depth is measured along its optical axis.
    rows = slice(int(h * 0.58), h)
    labels = cv2.resize(sem, (w, h), interpolation=cv2.INTER_NEAREST)[rows]
    ground_depth = depth[rows]
    columns = (2.0 * (np.arange(w) + 0.5) / w - 1.0) * math.tan(math.radians(fov_deg) / 2)
    right = ground_depth * columns
    valid = np.isfinite(ground_depth) & (ground_depth > 0.65) & (ground_depth < 4.5)
    return labels[valid], ground_depth[valid] + 0.25, right[valid]


def _surface_costs(labels: np.ndarray, forward: np.ndarray, right: np.ndarray) -> tuple[float, float, float, float]:
    near = forward < 3.50

    costs = []
    hazard = 0.0
    for low, high in ((-1.30, -0.40), (-0.40, 0.40), (0.40, 1.30)):
        region = labels[near & (right >= low) & (right < high)]
        road = int(np.count_nonzero(region == SEM_ROAD))
        curb = int(np.count_nonzero(region == SEM_CURB))
        nature = int(np.count_nonzero(region == SEM_NATURE))
        walk = int(np.count_nonzero((region == SEM_WALKABLE) | (region == SEM_CROSSWALK)))
        known = road + curb + nature + walk
        if known < max(24, 0.5 * len(region)):
            costs.append(2.5)
            continue
        costs.append(1.0 + (3.2 * road + 2.0 * curb + 4.5 * nature) / known)
        if low < 0.0 < high:
            if nature / known >= 0.40:
                hazard = 2.0
            elif road / known >= 0.28 and (road + curb) / known >= 0.45:
                hazard = 1.0
    return hazard, costs[0], costs[1], costs[2]


def _ground_risk_map(labels: np.ndarray, forward: np.ndarray, right: np.ndarray, ego: EgoState) -> GroundRiskMap:
    res, left_edge = 0.20, -3.0
    rows = np.floor(forward / res).astype(int)
    cols = np.floor((right - left_edge) / res).astype(int)
    road = (labels == SEM_ROAD) | (labels == SEM_NATURE)
    curb = labels == SEM_CURB
    observed = road | curb | (labels == SEM_WALKABLE) | (labels == SEM_CROSSWALK)
    valid = observed & (rows < 24) & (cols >= 0) & (cols < 30)
    idx = 30 * rows[valid] + cols[valid]
    count = np.bincount(idx, minlength=24 * 30).reshape(24, 30).astype(np.float32)
    risks = road[valid] + 0.60 * curb[valid]
    hazard = np.bincount(idx, weights=risks, minlength=24 * 30).reshape(24, 30).astype(np.float32)
    weights = cv2.blur(count, (3, 3))
    risk = cv2.blur(hazard, (3, 3)) / np.maximum(weights, 1.0)
    return GroundRiskMap(risk, ego.x, ego.z, ego.yaw, res, left_edge)


class LocalSurfaceSkill:
    def __init__(self, device: str, *, use_ground_map: bool = False) -> None:
        self.device = device
        self.use_ground_map = use_ground_map
        self.reset()

    def reset(self) -> None:
        self._last_pose: tuple[float, float, float] | None = None
        self._last_time = -math.inf
        self._costs: tuple[float, float, float, float] | None = None
        self._map: GroundRiskMap | None = None

    def update(self, ego: EgoState, obs: RawSensorBundle, road: RoadGeometry) -> GroundRiskMap | None:
        if obs.rgb is None or not obs.rgb.size or obs.depth is None or not obs.depth.size or road.scene_is_indoor:
            self.reset()
            return None
        moved = turned = False
        if self._last_pose is not None:
            x, z, yaw = self._last_pose
            moved = math.hypot(x - ego.x, z - ego.z) >= 0.4
            dyaw = yaw - ego.yaw
            turned = abs(math.atan2(math.sin(dyaw), math.cos(dyaw))) >= 0.22
        if obs.sim_time - self._last_time >= 0.35 or moved or turned:
            self._last_pose = (ego.x, ego.z, ego.yaw)
            self._last_time = obs.sim_time
            segmenter = MapillaryVistasSegmenter.get_shared(self.device)
            sem = segmenter.segment(obs.rgb) if segmenter is not None else None
            self._costs = None
            self._map = None
            if sem is not None:
                projected = _project_surface(sem, obs.depth, obs.rgb_fov_deg)
                self._costs = _surface_costs(*projected)
                if self.use_ground_map:
                    self._map = _ground_risk_map(*projected, ego)
        if self._costs is not None:
            road.surface_hazard_ahead, road.surface_left_cost, road.surface_center_cost, road.surface_right_cost = self._costs
        return self._map


def fit_curb(depth: np.ndarray | None, fov_deg: float) -> tuple[float, float, float] | None:
    """Return a curb normal and offset in body (forward, right) coordinates.

    Look for a longitudinal drop to the roadway. Fit the edge of the higher
    surface, not the more distant intersection of the ray with the road.
    """
    if depth is None or depth.ndim != 2 or min(depth.shape) < 32:
        return None
    h, w = depth.shape
    focal = .5 * w / math.tan(math.radians(fov_deg) * .5)
    rows = np.arange(int(.61 * h), h - 1)
    z = depth[rows]
    height = z * ((rows[:, None] + .5 - h / 2) / focal)
    # A step down is coherent across rows. Reject vertical facades,
    # slopes, missing pixels and isolated depth discontinuities.
    low, high = height[:, :-4], height[:, 4:]
    drop = high - low
    valid = ((np.abs(drop) > .068) & (np.abs(drop) < .215)
             & (np.minimum(low, high) > .56) & (np.minimum(low, high) < .735)
             & (np.maximum(low, high) > .73))
    y, u = np.nonzero(valid)
    if len(y) < 12:
        return None
    side = 1 if np.count_nonzero(drop[y, u] > 0) > len(y) / 2 else -1
    keep = drop[y, u] * side > 0
    y, u = y[keep], u[keep] + (4 if side < 0 else 0)
    if len(np.unique(y)) < 8:
        return None
    f = z[y, u]
    right = (u + 2 * side + .5 - w / 2) * f / focal
    forward = f + .25
    # Robust two-pass fit, discarding outliers at poles or parked cars.
    for _ in range(2):
        if len(forward) < 12 or np.ptp(forward) < .75:
            return None
        df = forward - forward.mean()
        slope = float(df @ (right - right.mean()) / (df @ df))
        offset = float(np.median(right - slope * forward))
        ok = np.abs(right - slope * forward - offset) < .085
        if ok.mean() < .65:
            return None
        forward, right = forward[ok], right[ok]
    if abs(slope) > .75 or not .08 < side * offset < 2.6:
        return None
    scale = side / math.hypot(1., slope)
    return -slope * scale, scale, offset * scale
