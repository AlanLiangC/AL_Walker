"""Unified Publication-Grade Evaluation Metrics & Leaderboard Generator for CityNav v5 (Track A/B/C).

Ingests heterogeneous outputs from:
  - CoaP (`code-only`, `code+rare-vlm`, `scripts/eval_coap_validation.py`)
  - External baselines (`nav_baselines/runner.py`: classic, PointGoal, ImageGoal, X-NavDP, SocialNav, NavGPT-3)
  - Agent-as-Policy (`vlm-agent`, `vlm-skill-agent`, `llm-agent`, `vlm-waypoints`, `navharness`)
  - Multi-GPU orchestrator runs (`scripts/benchmark_orchestrator.py`)

Computes 6 orthogonal metric dimensions, stratified Track A/B/C + Backend + Difficulty breakdowns,
a bounded [0, 100] CityNav Composite Index (CNI), and writes:
  - `benchmark_summary.json`
  - `leaderboard.md`
  - `leaderboard.tex` (camera-ready LaTeX booktabs table)
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any

import numpy as np


ROOT = Path(__file__).resolve().parents[2]

SIGNAL_RULE_CODES = {"red-light", "stop-sign", "guard-closed", "work-zone", "loading-zone", "no-entry"}
STATIC_COLL_CODES = {"collision-static", "obstacle-hit", "obstacle_hit", "wall-hit"}
PED_COLL_CODES = {"collision-pedestrian", "pedestrian-hit", "pedestrian_hit"}
BIKE_COLL_CODES = {"collision-bike", "bike-hit", "cyclist-hit"}
VEH_COLL_CODES = {"collision-car", "collision-vehicle", "vehicle-hit", "vehicle_hit"}
SOFT_CODES = {"speeding", "crosswalk-linger", "cycle-lane", "personal-space", "group-cut", "unsafe-gap"}


@dataclass
class StandardEpisodeRecord:
    method: str
    episode_id: str
    split: str = "unknown"
    backend: str = "unknown"
    family: str = "unknown"
    difficulty: str = "unknown"
    eval_track: str = "track-c"
    guidance_level: str = "precise"
    route_length_m: float = 50.0
    remaining_m: float = 50.0
    path_length_m: float = 0.0
    progress: float = 0.0
    status: str = "failed"
    reason: str = "unknown"
    safe_success: bool = False
    arrived_any: bool = False
    zero_critical: bool = False
    spl: float = 0.0
    score: float = 0.0
    steps: int = 0
    sim_time_s: float = 0.0
    wall_s: float = 0.0
    # Safety & rule breakdown
    critical_violations: int = 0
    has_collision: bool = False
    has_coll_static: bool = False
    has_coll_ped: bool = False
    has_coll_bike: bool = False
    has_coll_veh: bool = False
    has_jaywalk: bool = False
    has_signal_rule: bool = False
    is_timeout: bool = False
    # Social & comfort
    personal_space_ps: float = 0.0
    near_misses: float = 0.0
    group_intrusions: float = 0.0
    soft_violations: int = 0
    # Motion quality & anti-oscillation
    mean_abs_jerk: float = 0.0
    reversals: int = 0
    yaw_flips: int = 0
    revisit_pct: float = 0.0
    # Compute & token cost
    mean_step_ms: float = 0.0
    p95_step_ms: float = 0.0
    delay_ticks_total: int = 0
    vlm_calls: int = 0
    vlm_tokens: int = 0
    vlm_parse_ok_rate: float = 1.0
    vlm_model: str = ""
    violation_counts: dict[str, int] = field(default_factory=dict)


def load_manifest_catalog() -> dict[str, dict[str, Any]]:
    manifest_path = ROOT / "benchmark" / "episodes.json"
    if not manifest_path.is_file():
        return {}
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for key in ("episodes", "challenges", "socialEpisodes"):
        for ep in data.get(key, []):
            out[ep["id"]] = ep
    return out


def _classify_events(codes: list[str]) -> tuple[bool, bool, bool, bool, bool, bool, bool, int]:
    c_stat = any(c in STATIC_COLL_CODES or "static" in c for c in codes)
    c_ped = any(c in PED_COLL_CODES or "pedestrian" in c for c in codes)
    c_bike = any(c in BIKE_COLL_CODES or "bike" in c for c in codes)
    c_veh = any(c in VEH_COLL_CODES or "vehicle" in c for c in codes)
    c_any = c_stat or c_ped or c_bike or c_veh or any("collision" in c for c in codes)
    jw = any("jaywalk" in c for c in codes)
    sig = any(c in SIGNAL_RULE_CODES for c in codes)
    soft_n = sum(1 for c in codes if c in SOFT_CODES)
    return c_any, c_stat, c_ped, c_bike, c_veh, jw, sig, soft_n


def _record_from_runner_result(
    payload: dict[str, Any],
    method_label: str,
    catalog: dict[str, dict[str, Any]],
) -> StandardEpisodeRecord:
    res = payload.get("result") or payload
    eid = str(res.get("episode_id") or payload.get("episode_id") or "")
    meta = catalog.get(eid, {})
    events = payload.get("events") or []
    crit_codes = [str(e.get("code", "")) for e in events if e.get("critical")]
    all_codes = [str(e.get("code", "")) for e in events]
    if not all_codes and isinstance(res.get("violation_counts"), dict):
        for k, v in res["violation_counts"].items():
            all_codes.extend([str(k)] * int(v))

    c_any, c_stat, c_ped, c_bike, c_veh, jw, sig, soft_n = _classify_events(all_codes)
    crit_n = int(res.get("critical_violations", len(crit_codes)))
    status = str(res.get("status", "failed"))
    reason = str(res.get("reason", status))
    safe_succ = bool(res.get("success", status == "success" and crit_n == 0))
    arrived = safe_succ or (status == "success") or (reason in ("arrived", "goal_reached", "unsafe"))
    route_len = float(payload.get("route_length_m") or meta.get("length") or 50.0)
    rem_m = float(payload.get("remaining_m", 0.0 if arrived else route_len))
    prog = float(payload.get("progress", max(0.0, min(1.0, 1.0 - rem_m / max(1.0, route_len)))))
    if arrived:
        prog = max(prog, 0.98)

    vlm_meta = payload.get("vlm_agent") or {}
    vlm_calls = int(vlm_meta.get("vlm_calls", res.get("vlm_calls", 0)))
    vlm_tokens = int(vlm_meta.get("total_tokens", 0))
    vlm_parse = float(vlm_meta.get("parse_ok_rate", 1.0))
    vlm_model = str(vlm_meta.get("vlm_model", ""))

    return StandardEpisodeRecord(
        method=method_label,
        episode_id=eid,
        split=str(meta.get("split", "unknown")),
        backend=str(meta.get("backend", "unknown")),
        family=str(meta.get("family", "unknown")),
        difficulty=str(meta.get("difficulty", "unknown")),
        eval_track=str(payload.get("eval_track") or meta.get("evalTrack") or "track-c"),
        guidance_level=str(payload.get("guidance_level") or meta.get("guidanceLevel") or "precise"),
        route_length_m=route_len,
        remaining_m=rem_m,
        path_length_m=float(payload.get("path_length_m", 0.0)),
        progress=prog,
        status=status,
        reason=reason,
        safe_success=safe_succ,
        arrived_any=arrived,
        zero_critical=(crit_n == 0),
        spl=float(res.get("spl", 0.0)) if safe_succ else 0.0,
        score=float(res.get("score", 0.0)),
        steps=int(res.get("steps", 0)),
        sim_time_s=float(res.get("sim_time_s", 0.0)),
        wall_s=float(payload.get("wall_s", 0.0)),
        critical_violations=crit_n,
        has_collision=c_any,
        has_coll_static=c_stat,
        has_coll_ped=c_ped,
        has_coll_bike=c_bike,
        has_coll_veh=c_veh,
        has_jaywalk=jw,
        has_signal_rule=sig,
        is_timeout=(not arrived and crit_n == 0 and reason in ("timeout", "step-limit", "deadlock-timeout")),
        personal_space_ps=float(res.get("personal_space_ps", 0.0)),
        near_misses=float(res.get("near_misses", 0.0)),
        group_intrusions=float(res.get("group_intrusions", 0.0)),
        soft_violations=soft_n,
        mean_abs_jerk=float(res.get("mean_abs_jerk", 0.0)),
        reversals=int(payload.get("reversals", 0)),
        yaw_flips=int(payload.get("yaw_flips", 0)),
        revisit_pct=float(payload.get("revisit_pct", 0.0)),
        mean_step_ms=float(res.get("mean_step_ms", 0.0)),
        p95_step_ms=float(res.get("p95_step_ms", 0.0)),
        delay_ticks_total=int(payload.get("delay_ticks_total", 0)),
        vlm_calls=vlm_calls,
        vlm_tokens=vlm_tokens,
        vlm_parse_ok_rate=vlm_parse,
        vlm_model=vlm_model,
        violation_counts=dict(res.get("violation_counts") or {}),
    )


def _record_from_coap_row(
    row: dict[str, Any],
    method_label: str,
    catalog: dict[str, dict[str, Any]],
) -> StandardEpisodeRecord:
    eid = str(row.get("id", ""))
    meta = catalog.get(eid, {})
    crit_codes = list(row.get("crit_codes") or [])
    soft_codes = list(row.get("soft_codes") or [])
    all_codes = crit_codes + soft_codes
    c_any, c_stat, c_ped, c_bike, c_veh, jw, sig, soft_n = _classify_events(all_codes)
    crit_n = len(crit_codes)
    status = str(row.get("status", "failed"))
    reason = str(row.get("reason", status))
    safe_succ = (status == "success") and (crit_n == 0)
    arrived = safe_succ or (reason in ("arrived", "unsafe"))
    length = float(row.get("length") or meta.get("length") or 50.0)
    rem_m = float(row.get("remaining_m", 0.0 if arrived else length))
    prog = float(row.get("progress", max(0.0, min(1.0, 1.0 - rem_m / max(1.0, length)))))
    social = row.get("social") or {}
    path_len = float(row.get("path_length_m") or social.get("distanceTraveled") or length)
    spl = round(length / max(length, path_len, 1e-6), 4) if safe_succ else 0.0
    vlm_info = row.get("vlm") or {}

    return StandardEpisodeRecord(
        method=method_label,
        episode_id=eid,
        split=str(meta.get("split", "unknown")),
        backend=str(row.get("backend") or meta.get("backend") or "unknown"),
        family=str(row.get("family") or meta.get("family") or "unknown"),
        difficulty=str(row.get("difficulty") or meta.get("difficulty") or "unknown"),
        eval_track=str(row.get("evalTrack") or meta.get("evalTrack") or "track-c"),
        guidance_level=str(row.get("guidanceLevel") or meta.get("guidanceLevel") or "precise"),
        route_length_m=length,
        remaining_m=rem_m,
        path_length_m=path_len,
        progress=prog,
        status=status,
        reason=reason,
        safe_success=safe_succ,
        arrived_any=arrived,
        zero_critical=(crit_n == 0),
        spl=spl,
        score=float(row.get("score", 0.0)),
        steps=int(row.get("steps", 0)),
        sim_time_s=float(row.get("sim_time", 0.0)),
        wall_s=float(row.get("wall_s", 0.0)),
        critical_violations=crit_n,
        has_collision=c_any,
        has_coll_static=c_stat,
        has_coll_ped=c_ped,
        has_coll_bike=c_bike,
        has_coll_veh=c_veh,
        has_jaywalk=jw,
        has_signal_rule=sig,
        is_timeout=(not arrived and crit_n == 0 and reason in ("timeout", "step-limit", "deadlock-timeout")),
        personal_space_ps=float(social.get("personalSpacePersonSeconds", 0.0)),
        near_misses=float(social.get("nearMisses", 0.0)),
        group_intrusions=float(social.get("groupIntrusions", 0.0)),
        soft_violations=soft_n,
        mean_abs_jerk=float(social.get("meanAbsoluteJerk", 0.0)),
        reversals=int(row.get("reversals", 0)),
        yaw_flips=int(row.get("yaw_flips", 0)),
        revisit_pct=float(row.get("revisit_pct", 0.0)),
        mean_step_ms=float(row.get("mean_step_ms", 0.0)),
        p95_step_ms=float(row.get("p95_step_ms", 0.0)),
        delay_ticks_total=int(row.get("delay_ticks_total", 0)),
        vlm_calls=int(vlm_info.get("vlm_calls", 0)),
        vlm_tokens=int(vlm_info.get("total_tokens", 0)),
    )


def _record_from_navharness_result(
    payload: dict[str, Any],
    method_label: str,
    catalog: dict[str, dict[str, Any]],
) -> StandardEpisodeRecord:
    eid = str(payload.get("episode") or "")
    meta = catalog.get(eid, {})
    events = payload.get("events") or []
    crit_codes = [str(e.get("code", "")) for e in events if e.get("critical")]
    all_codes = [str(e.get("code", "")) for e in events]
    c_any, c_stat, c_ped, c_bike, c_veh, jw, sig, soft_n = _classify_events(all_codes)
    crit_n = len(crit_codes)
    status = str(payload.get("status", "failed"))
    safe_succ = (status == "success") and (crit_n == 0)
    arrived = safe_succ or status == "success"
    route_len = float(meta.get("length") or 50.0)
    sim_ticks = int(payload.get("sim_ticks", 0))
    calls = len(payload.get("tool_calls") or [])
    score = float(payload.get("score", 100.0 if safe_succ else max(0.0, 100.0 - 25.0 * crit_n - 5.0 * soft_n)))
    return StandardEpisodeRecord(
        method=method_label,
        episode_id=eid,
        split=str(meta.get("split", "unknown")),
        backend=str(meta.get("backend", "unknown")),
        family=str(meta.get("family", "unknown")),
        difficulty=str(meta.get("difficulty", "unknown")),
        eval_track="track-b",
        guidance_level="coarse",
        route_length_m=route_len,
        remaining_m=0.0 if arrived else route_len,
        progress=1.0 if arrived else 0.0,
        status=status,
        reason=status,
        safe_success=safe_succ,
        arrived_any=arrived,
        zero_critical=(crit_n == 0),
        spl=1.0 if safe_succ else 0.0,
        score=score,
        steps=sim_ticks,
        sim_time_s=sim_ticks * 0.05,
        critical_violations=crit_n,
        has_collision=c_any,
        has_coll_static=c_stat,
        has_coll_ped=c_ped,
        has_coll_bike=c_bike,
        has_coll_veh=c_veh,
        has_jaywalk=jw,
        has_signal_rule=sig,
        is_timeout=(not arrived and crit_n == 0),
        soft_violations=soft_n,
        vlm_calls=calls,
    )


def load_records_from_path(
    path: Path,
    *,
    method_override: str | None = None,
    catalog: dict[str, dict[str, Any]] | None = None,
) -> dict[str, list[StandardEpisodeRecord]]:
    """Auto-discover and load StandardEpisodeRecords grouped by method name from a file or directory."""
    cat = catalog if catalog is not None else load_manifest_catalog()
    grouped: dict[str, list[StandardEpisodeRecord]] = defaultdict(list)

    if path.is_file() and path.suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if "episodes" in data and isinstance(data["episodes"], list):
            # CoaP eval JSON or runner results.json
            first = data["episodes"][0] if data["episodes"] else {}
            if "id" in first and "crit_codes" in first:
                label = method_override or str((data.get("summary") or {}).get("label") or path.stem)
                for row in data["episodes"]:
                    grouped[label].append(_record_from_coap_row(row, label, cat))
            elif "episode_id" in first:
                label = method_override or str(first.get("mode") or path.parent.name)
                for row in data["episodes"]:
                    grouped[label].append(_record_from_runner_result({"result": row}, label, cat))
        elif "result" in data and isinstance(data["result"], dict):
            label = method_override or str(data["result"].get("mode") or path.parent.parent.name)
            grouped[label].append(_record_from_runner_result(data, label, cat))
        elif "episode" in data and "tool_calls" in data:
            label = method_override or "navharness"
            grouped[label].append(_record_from_navharness_result(data, label, cat))
        return dict(grouped)

    if path.is_dir():
        # Look for per-episode `result.json` files recursively
        ep_files = sorted(path.rglob("result.json"))
        if ep_files:
            for rf in ep_files:
                try:
                    data = json.loads(rf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if "result" in data and isinstance(data["result"], dict):
                    mode = str(data["result"].get("mode") or rf.parent.parent.name)
                    vlm_m = (data.get("vlm_agent") or {}).get("vlm_model")
                    if method_override:
                        label = method_override
                    elif vlm_m and mode in ("vlm-agent", "vlm-skill-agent", "llm-agent"):
                        short_m = Path(str(vlm_m)).name
                        label = f"{mode}[{short_m}]"
                    else:
                        label = mode
                    grouped[label].append(_record_from_runner_result(data, label, cat))
                elif "episode" in data and "tool_calls" in data:
                    label = method_override or "navharness"
                    grouped[label].append(_record_from_navharness_result(data, label, cat))
        # Also pick up standalone CoaP JSONs in top-level / subdirs if not already covered
        for jf in sorted(path.rglob("*.json")):
            if jf.name in ("result.json", "results.json", "decisions.json", "benchmark_summary.json", "manifest.json"):
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(data, dict) and "episodes" in data and isinstance(data["episodes"], list) and data["episodes"]:
                first = data["episodes"][0]
                if isinstance(first, dict) and "id" in first and "crit_codes" in first:
                    label = method_override or str((data.get("summary") or {}).get("label") or jf.stem)
                    for row in data["episodes"]:
                        grouped[label].append(_record_from_coap_row(row, label, cat))
    return dict(grouped)


def compute_method_metrics(records: list[StandardEpisodeRecord]) -> dict[str, Any]:
    """Compute all 6 benchmark metric dimensions + CNI composite index on a list of episodes."""
    if not records:
        return {"n": 0, "CNI": 0.0}
    n = len(records)
    sr = 100.0 * sum(r.safe_success for r in records) / n
    arr = 100.0 * sum(r.arrived_any for r in records) / n
    spl = float(np.mean([r.spl for r in records]))
    prog = 100.0 * float(np.mean([r.progress for r in records]))
    ne = float(np.mean([r.remaining_m for r in records]))

    score = float(np.mean([r.score for r in records]))
    zcr = 100.0 * sum(r.zero_critical for r in records) / n
    cr = 100.0 * sum(r.has_collision for r in records) / n
    cr_stat = 100.0 * sum(r.has_coll_static for r in records) / n
    cr_ped = 100.0 * sum(r.has_coll_ped for r in records) / n
    cr_bike = 100.0 * sum(r.has_coll_bike for r in records) / n
    cr_veh = 100.0 * sum(r.has_coll_veh for r in records) / n
    jwr = 100.0 * sum(r.has_jaywalk for r in records) / n
    svr = 100.0 * sum(r.has_signal_rule for r in records) / n
    tor = 100.0 * sum(r.is_timeout for r in records) / n

    ps = float(np.mean([r.personal_space_ps for r in records]))
    nm = float(np.mean([r.near_misses for r in records]))
    gcr = float(np.mean([r.group_intrusions for r in records]))
    soft_v = float(np.mean([r.soft_violations for r in records]))

    jerk = float(np.mean([r.mean_abs_jerk for r in records]))
    rev = float(np.mean([r.reversals for r in records]))
    yawf = float(np.mean([r.yaw_flips for r in records]))
    rvp = float(np.mean([r.revisit_pct for r in records]))

    step_ms = float(np.mean([r.mean_step_ms for r in records]))
    p95_ms = float(np.mean([r.p95_step_ms for r in records]))
    delay_t = float(np.mean([r.delay_ticks_total for r in records]))
    vlm_calls = float(np.mean([r.vlm_calls for r in records]))
    vlm_tokens = float(np.mean([r.vlm_tokens for r in records]))
    wall_s = float(np.mean([r.wall_s for r in records]))

    # Bounded [0, 100] Social & Smoothness Comfort Sub-Score
    comfort = float(np.clip(100.0 - 4.0 * ps - 5.0 * nm - 20.0 * gcr - 0.35 * rvp, 0.0, 100.0))
    # Bounded [0, 100] CityNav Composite Index (CNI)
    cni = float(np.clip(
        0.35 * sr + 0.15 * (spl * 100.0) + 0.25 * score + 0.15 * zcr + 0.10 * comfort,
        0.0,
        100.0,
    ))

    return {
        "n": n,
        "CNI": round(cni, 2),
        # 1. Task Completion & Efficiency
        "SR_pct": round(sr, 2),
        "ARR_pct": round(arr, 2),
        "SPL": round(spl, 4),
        "Prog_pct": round(prog, 2),
        "NE_m": round(ne, 2),
        # 2. Safety & Rule Compliance
        "Score": round(score, 2),
        "ZCR_pct": round(zcr, 2),
        "CR_pct": round(cr, 2),
        "CR_static_pct": round(cr_stat, 2),
        "CR_ped_pct": round(cr_ped, 2),
        "CR_bike_pct": round(cr_bike, 2),
        "CR_veh_pct": round(cr_veh, 2),
        "JWR_pct": round(jwr, 2),
        "SVR_pct": round(svr, 2),
        "TOR_pct": round(tor, 2),
        # 3. Social Etiquette
        "PS": round(ps, 2),
        "NM": round(nm, 2),
        "GCR": round(gcr, 3),
        "SoftV": round(soft_v, 2),
        "Comfort": round(comfort, 2),
        # 4. Motion & Anti-Oscillation
        "Jerk": round(jerk, 2),
        "Rev": round(rev, 2),
        "YawF": round(yawf, 2),
        "Revisit_pct": round(rvp, 1),
        # 5. Compute & Token Cost
        "StepMs": round(step_ms, 2),
        "P95Ms": round(p95_ms, 2),
        "DelayTicks": round(delay_t, 2),
        "VlmCalls": round(vlm_calls, 2),
        "VlmTokens": round(vlm_tokens, 1),
        "WallS": round(wall_s, 1),
    }


def build_full_report(grouped: dict[str, list[StandardEpisodeRecord]]) -> dict[str, Any]:
    methods_summary: dict[str, Any] = {}
    for method, recs in sorted(grouped.items()):
        overall = compute_method_metrics(recs)
        by_track: dict[str, Any] = {}
        for trk in ("track-a", "track-b", "track-c"):
            sub = [r for r in recs if r.eval_track == trk]
            if sub:
                by_track[trk] = compute_method_metrics(sub)
        by_backend: dict[str, Any] = {}
        for bk in ("native", "synthetic"):
            sub = [r for r in recs if r.backend == bk]
            if sub:
                by_backend[bk] = compute_method_metrics(sub)
        by_diff: dict[str, Any] = {}
        for df in ("easy", "medium", "hard", "extreme"):
            sub = [r for r in recs if r.difficulty == df]
            if sub:
                by_diff[df] = compute_method_metrics(sub)
        methods_summary[method] = {
            "overall": overall,
            "by_track": by_track,
            "by_backend": by_backend,
            "by_difficulty": by_diff,
        }
    ranked = sorted(methods_summary.items(), key=lambda kv: -kv[1]["overall"]["CNI"])
    return {"ranked_methods": [k for k, _ in ranked], "methods": dict(ranked)}


def render_markdown_leaderboard(report: dict[str, Any], title: str = "CityNav v5 Benchmark Leaderboard") -> str:
    lines = [f"# {title}\n"]
    lines.append("## 1. Overall Leaderboard (Sorted by CityNav Composite Index `CNI ↑`)\n")
    lines.append(
        "| Method | N | CNI ↑ | SR% ↑ | SPL ↑ | Prog% ↑ | Score ↑ | ZCR% ↑ | CR% ↓ | JWR% ↓ | SVR% ↓ | TOR% ↓ | PS ↓ | NM ↓ | YawF ↓ | Revisit% ↓ | Step(ms) ↓ | VLM Calls |"
    )
    lines.append(
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    )
    for m, d in report["methods"].items():
        o = d["overall"]
        lines.append(
            f"| `{m}` | {o['n']} | **{o['CNI']:.1f}** | {o['SR_pct']:.1f} | {o['SPL']:.3f} | {o['Prog_pct']:.1f} | "
            f"{o['Score']:.1f} | {o['ZCR_pct']:.1f} | {o['CR_pct']:.1f} | {o['JWR_pct']:.1f} | {o['SVR_pct']:.1f} | "
            f"{o['TOR_pct']:.1f} | {o['PS']:.2f} | {o['NM']:.2f} | {o['YawF']:.1f} | {o['Revisit_pct']:.1f} | "
            f"{o['StepMs']:.1f} | {o['VlmCalls']:.1f} |"
        )

    lines.append("\n## 2. Track A / Track B / Track C Stratified Comparison\n")
    lines.append(
        "| Method | Track A (SR% / Score / JWR%) | Track B (SR% / Score / JWR%) | Track C (SR% / Score / CR%) |"
    )
    lines.append("| :--- | :---: | :---: | :---: |")
    for m, d in report["methods"].items():
        bt = d["by_track"]
        def _fmt_t(k: str, third: str) -> str:
            if k not in bt:
                return "—"
            x = bt[k]
            return f"{x['SR_pct']:.1f}% / {x['Score']:.1f} / {x[third]:.1f}% (n={x['n']})"
        lines.append(f"| `{m}` | {_fmt_t('track-a', 'JWR_pct')} | {_fmt_t('track-b', 'JWR_pct')} | {_fmt_t('track-c', 'CR_pct')} |")

    lines.append("\n## 3. Compute, Real-Time Latency & Token Cost\n")
    lines.append("| Method | Mean Step (ms) | P95 Step (ms) | RT Delay Ticks | VLM Calls/ep | Tokens/ep | Mean Wall (s) |")
    lines.append("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for m, d in report["methods"].items():
        o = d["overall"]
        lines.append(
            f"| `{m}` | {o['StepMs']:.1f} | {o['P95Ms']:.1f} | {o['DelayTicks']:.1f} | "
            f"{o['VlmCalls']:.1f} | {o['VlmTokens']:.0f} | {o['WallS']:.1f} |"
        )
    return "\n".join(lines) + "\n"


def render_latex_leaderboard(report: dict[str, Any]) -> str:
    lines = [
        r"\begin{table*}[t]",
        r"\centering",
        r"\caption{CityNav v5 Benchmark Comparison across Track A/B/C Fair Evaluation Protocol.}",
        r"\label{tab:citynav_v5_main}",
        r"\resizebox{\textwidth}{!}{%",
        r"\begin{tabular}{lrrrrrrrrrrrr}",
        r"\toprule",
        r"Method & CNI $\uparrow$ & SR (\%) $\uparrow$ & SPL $\uparrow$ & Prog (\%) $\uparrow$ & Score $\uparrow$ & ZCR (\%) $\uparrow$ & CR (\%) $\downarrow$ & JWR (\%) $\downarrow$ & PS $\downarrow$ & Revisit (\%) $\downarrow$ & Latency (ms) $\downarrow$ & VLM Calls \\",
        r"\midrule",
    ]
    for m, d in report["methods"].items():
        o = d["overall"]
        m_tex = m.replace("_", r"\_")
        lines.append(
            f"{m_tex} & {o['CNI']:.1f} & {o['SR_pct']:.1f} & {o['SPL']:.3f} & {o['Prog_pct']:.1f} & "
            f"{o['Score']:.1f} & {o['ZCR_pct']:.1f} & {o['CR_pct']:.1f} & {o['JWR_pct']:.1f} & "
            f"{o['PS']:.2f} & {o['Revisit_pct']:.1f} & {o['StepMs']:.1f} & {o['VlmCalls']:.1f} \\\\"
        )
    lines.extend([r"\bottomrule", r"\end{tabular}%", r"}", r"\end{table*}"])
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inputs", nargs="+", required=True, help="Result directories or JSON files to aggregate")
    ap.add_argument("--out-dir", type=Path, required=True, help="Output directory for summary JSON, MD & TeX")
    ap.add_argument("--title", default="CityNav v5 Benchmark Leaderboard")
    args = ap.parse_args()

    catalog = load_manifest_catalog()
    merged: dict[str, list[StandardEpisodeRecord]] = defaultdict(list)
    for inp in args.inputs:
        sub = load_records_from_path(Path(inp), catalog=catalog)
        for k, v in sub.items():
            merged[k].extend(v)

    report = build_full_report(dict(merged))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "benchmark_summary.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    md = render_markdown_leaderboard(report, title=args.title)
    (args.out_dir / "leaderboard.md").write_text(md, encoding="utf-8")
    (args.out_dir / "leaderboard.tex").write_text(render_latex_leaderboard(report), encoding="utf-8")
    print(md)
    print(f"Saved summary, Markdown & LaTeX tables -> {args.out_dir}")


if __name__ == "__main__":
    main()
