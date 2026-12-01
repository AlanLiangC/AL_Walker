"""Automated failure forensics & physical-sensor trajectory summarizer for offline LLM evolution."""
from __future__ import annotations

from collections import Counter
from typing import Any

from nav_cap.eval.metrics import EpisodeResult


def _primary_failure_mode(res: EpisodeResult) -> str:
    if res.success:
        if res.group_intrusions > 0:
            return "soft:group-cut"
        if res.personal_space_ps > 1.2:
            return "soft:personal-space"
        return "ok"
    if res.violation_counts:
        top_code = max(res.violation_counts.items(), key=lambda kv: kv[1])[0]
        return f"rule:{top_code}"
    return f"status:{res.reason}"


def build_failure_report(
    results: list[EpisodeResult],
    summary: dict[str, Any],
    *,
    max_cases: int = 4,
) -> dict[str, Any]:
    """Compress batch rollout results into a compact, actionable physical failure dossier."""
    mode_counts = Counter(_primary_failure_mode(r) for r in results if _primary_failure_mode(r) != "ok")
    problematic = [r for r in results if not r.success or r.group_intrusions > 0 or r.personal_space_ps > 1.2]
    # Prioritize critical failures & timeouts first, then lowest safety score
    problematic.sort(key=lambda r: (1 if r.success else 0, -r.critical_violations, r.score))

    cases: list[dict[str, Any]] = []
    for r in problematic[:max_cases]:
        # Keep the last 6 diagnostic keyframes before failure/end
        tail = r.failure_slice[-6:] if r.failure_slice else []
        compact_tail = []
        for s in tail:
            ego = s.get("ego", {})
            road = s.get("road", {})
            tl = s.get("traffic", {})
            act = s.get("action", {})
            ags = s.get("agents", [])
            compact_tail.append(
                {
                    "t": s.get("t"),
                    "skill": s.get("skill"),
                    "mode": s.get("mode_tag"),
                    "v": ego.get("speed"),
                    "stuck_s": ego.get("stuck_s"),
                    "d_lat": road.get("center_offset_m"),
                    "kappa": road.get("max_curvature"),
                    "clear_lrf": [road.get("left_clear_m"), road.get("right_clear_m"), road.get("front_clear_m")],
                    "tl": f"{tl.get('state')}@{tl.get('dist_m')}m({tl.get('source')})",
                    "act": f"thr={act.get('throttle')},turn={act.get('turn')},brk={act.get('brake')},sh={act.get('shield_reason')}",
                    "near_agents": [
                        f"{a.get('type')}@{a.get('dist_m')}m(ttc={a.get('ttc_s')})" for a in ags[:3]
                    ],
                }
            )
        cases.append(
            {
                "episode_id": r.episode_id,
                "primary_mode": _primary_failure_mode(r),
                "status": r.status,
                "reason": r.reason,
                "score": r.score,
                "violations": r.violation_counts,
                "personal_space_ps": round(r.personal_space_ps, 2),
                "group_intrusions": r.group_intrusions,
                "near_misses": r.near_misses,
                "sim_time_s": round(r.sim_time_s, 1),
                "top_skills": sorted(r.active_skill_histogram.items(), key=lambda kv: -kv[1])[:4],
                "pre_failure_trace": compact_tail,
            }
        )

    return {
        "summary": summary,
        "failure_clusters": dict(mode_counts.most_common(6)),
        "representative_cases": cases,
    }
