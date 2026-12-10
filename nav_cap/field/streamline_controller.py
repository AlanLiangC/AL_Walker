"""Unified StreamlineController powered by Route-Guided Smooth Trajectory Lattice Planner.

Preserves backward-compatible interface (evaluate_field, sample_bev_arrows,
compute_action) while using the receding-horizon smooth curvature lattice as
the primary trajectory generator for high success rate and silky-smooth motion.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from nav_cap.field.gate_field import apply_gate_field
from nav_cap.field.manifold_field import eval_manifold_sdf_field
from nav_cap.field.social_field import eval_social_vortex_field
from nav_cap.field.trajectory_lattice import SmoothTrajectoryLatticePlanner
from nav_cap.types import ActionCommand, FieldParams, WorldState


class StreamlineController:
    """High-smoothness Receding-Horizon Trajectory Lattice Controller + BEV field sampler."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.lattice = SmoothTrajectoryLatticePlanner(cfg)
        self._last_streamline: list[tuple[float, float]] = []

    def reset(self, *, seed: int | None = None) -> None:
        self.lattice.reset(seed=seed)
        self._last_streamline = []

    def evaluate_field(
        self,
        px: float,
        pz: float,
        world: WorldState,
        params: FieldParams,
        *,
        s_hint: float | None = None,
    ) -> tuple[float, float]:
        vx_m, vz_m, tx, tz, s_val = eval_manifold_sdf_field(px, pz, world, params, s_hint=s_hint)
        vx_s, vz_s = eval_social_vortex_field(px, pz, tx, tz, world, params)
        vx = vx_m + vx_s
        vz = vz_m + vz_s
        vx, vz = apply_gate_field(vx, vz, tx, tz, s_val, world, params)
        spd = float(np.hypot(vx, vz))
        v_cap = max(0.0, params.v_max)
        if spd > v_cap and spd > 1e-6:
            scale = v_cap / spd
            vx *= scale
            vz *= scale
        return vx, vz

    def compute_action(
        self,
        world: WorldState,
        params: FieldParams,
    ) -> tuple[ActionCommand, list[tuple[float, float]]]:
        act, best_arc = self.lattice.compute_action(world, params)
        self._last_streamline = best_arc
        return act, best_arc

    @property
    def last_candidate_arcs(self) -> list[dict[str, Any]]:
        return self.lattice.last_candidate_arcs

    def sample_bev_arrows(
        self,
        world: WorldState,
        params: FieldParams,
        *,
        half_extent_m: float = 6.5,
        grid_count: int = 9,
    ) -> list[dict[str, float]]:
        ego = world.ego
        xs = np.linspace(ego.x - half_extent_m, ego.x + half_extent_m, grid_count)
        zs = np.linspace(ego.z - half_extent_m, ego.z + half_extent_m, grid_count)
        arrows: list[dict[str, float]] = []
        for x in xs:
            for z in zs:
                vx, vz = self.evaluate_field(float(x), float(z), world, params, s_hint=world.road.s)
                arrows.append(
                    {
                        "x": round(float(x), 2),
                        "z": round(float(z), 2),
                        "vx": round(float(vx), 2),
                        "vz": round(float(vz), 2),
                    }
                )
        return arrows
