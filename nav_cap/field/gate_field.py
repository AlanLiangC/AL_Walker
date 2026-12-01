"""Spatio-temporal traffic gate field v_gate(p, t) for signals, stop signs & yield gaps."""
from __future__ import annotations

from nav_cap.types import FieldParams, WorldState


def apply_gate_field(
    vx: float,
    vz: float,
    tx: float,
    tz: float,
    s_query: float,
    world: WorldState,
    params: FieldParams,
) -> tuple[float, float]:
    """Dampen tangential forward velocity smoothly ahead of active traffic gates."""
    if params.full_stop_hold or params.yield_wait:
        along = vx * tx + vz * tz
        if along > 0.0:
            vx -= tx * along
            vz -= tz * along
        return vx * 0.15, vz * 0.15

    if not params.stop_line_active:
        return vx, vz

    # Distance from query point to estimated stop line along route arc length
    stop_s = world.road.s + params.stop_line_dist_m
    dist_before_stop = stop_s - s_query
    brake_zone = 6.5

    if -0.5 < dist_before_stop < brake_zone:
        along = vx * tx + vz * tz
        if along > 0.0:
            gate_ratio = max(0.0, min(1.0, (dist_before_stop - 0.85) / (brake_zone - 0.85)))
            factor = gate_ratio ** 1.45
            reduce_along = along * (1.0 - factor)
            vx -= tx * reduce_along
            vz -= tz * reduce_along

    return vx, vz
