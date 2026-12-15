"""Structured CityNav social-navigation evaluation metrics aligned with SocialMetrics & rules.mjs."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from typing import Any

import numpy as np


@dataclass
class MovementWatchdog:
    """Optional common episode cutoff used for accelerated validation."""

    seconds: float
    anchor: tuple[float, float] | None = None
    anchor_time: float = 0.0

    def expired(self, position: tuple[float, float], sim_time: float) -> bool:
        if self.seconds <= 0:
            return False
        if self.anchor is None or math.dist(position, self.anchor) >= 0.50:
            self.anchor = position
            self.anchor_time = sim_time
        return sim_time - self.anchor_time >= self.seconds


@dataclass
class EpisodeResult:
    episode_id: str
    robot_id: str
    mode: str
    status: str                           # "success" | "failed" | "running"
    reason: str                           # "arrived" | "unsafe" | "timeout" | "critical-rule"
    success: bool
    score: float
    sim_time_s: float
    steps: int
    spl: float
    critical_violations: int
    violation_counts: dict[str, int] = field(default_factory=dict)
    personal_space_ps: float = 0.0
    group_intrusions: int = 0
    near_misses: int = 0
    pedestrian_contacts: int = 0
    min_clearance_m: float | None = None
    min_ttc_s: float | None = None
    mean_abs_accel: float = 0.0
    mean_abs_jerk: float = 0.0
    mean_step_ms: float = 0.0
    p95_step_ms: float = 0.0
    vlm_calls: int = 0
    vlm_call_rate_pct: float = 0.0
    fallback_rate_pct: float = 0.0
    active_skill_histogram: dict[str, int] = field(default_factory=dict)
    failure_slice: list[dict[str, Any]] = field(default_factory=list)
    presentation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_composite_score(summary: dict[str, Any], weights: dict[str, float] | None = None) -> float:
    w = weights or {
        "success_rate": 100.0,
        "mean_score": 0.55,
        "spl": 12.0,
        "critical_rate": -20.0,
        "personal_space_ps": -6.0,
        "group_intrusions": -9.0,
        "timeout_rate": -15.0,
    }
    return float(
        w.get("success_rate", 100.0) * summary.get("success_rate", 0.0)
        + w.get("mean_score", 0.55) * summary.get("mean_score", 0.0)
        + w.get("spl", 12.0) * summary.get("mean_spl", 0.0)
        + w.get("critical_rate", -20.0) * summary.get("critical_rate", 0.0)
        + w.get("personal_space_ps", -6.0) * summary.get("mean_personal_space_ps", 0.0)
        + w.get("group_intrusions", -9.0) * summary.get("mean_group_intrusions", 0.0)
        + w.get("timeout_rate", -15.0) * summary.get("timeout_rate", 0.0)
    )


def aggregate_results(results: list[EpisodeResult], weights: dict[str, float] | None = None) -> dict[str, Any]:
    if not results:
        return {"count": 0, "composite_objective": 0.0}
    n = len(results)
    sr = sum(1 for r in results if r.success) / n
    timeout_rate = sum(1 for r in results if r.reason == "timeout") / n
    crit_rate = sum(1 for r in results if r.critical_violations > 0) / n
    viol_totals: dict[str, int] = {}
    for r in results:
        for k, v in r.violation_counts.items():
            viol_totals[k] = viol_totals.get(k, 0) + v

    min_clrs = [r.min_clearance_m for r in results if r.min_clearance_m is not None]
    min_ttcs = [r.min_ttc_s for r in results if r.min_ttc_s is not None]
    summary = {
        "count": n,
        "success_count": sum(1 for r in results if r.success),
        "success_rate": round(sr, 4),
        "mean_spl": round(float(np.mean([r.spl for r in results])), 4),
        "mean_score": round(float(np.mean([r.score for r in results])), 2),
        "critical_rate": round(crit_rate, 4),
        "timeout_rate": round(timeout_rate, 4),
        "mean_personal_space_ps": round(float(np.mean([r.personal_space_ps for r in results])), 3),
        "mean_group_intrusions": round(float(np.mean([r.group_intrusions for r in results])), 3),
        "mean_near_misses": round(float(np.mean([r.near_misses for r in results])), 3),
        "mean_pedestrian_contacts": round(float(np.mean([r.pedestrian_contacts for r in results])), 3),
        "worst_clearance_m": round(float(min(min_clrs)), 3) if min_clrs else None,
        "worst_ttc_s": round(float(min(min_ttcs)), 3) if min_ttcs else None,
        "mean_abs_jerk": round(float(np.mean([r.mean_abs_jerk for r in results])), 3),
        "mean_step_ms": round(float(np.mean([r.mean_step_ms for r in results])), 2),
        "p95_step_ms": round(float(np.mean([r.p95_step_ms for r in results])), 2),
        "mean_vlm_call_rate_pct": round(float(np.mean([r.vlm_call_rate_pct for r in results])), 3),
        "total_vlm_calls": int(sum(r.vlm_calls for r in results)),
        "mean_fallback_rate_pct": round(float(np.mean([r.fallback_rate_pct for r in results])), 3),
        "violation_totals": viol_totals,
    }
    summary["composite_objective"] = round(compute_composite_score(summary, weights), 3)
    return summary
