"""Parallel & rendered benchmark runner for AL_Walker CoaP framework."""
from __future__ import annotations

from collections import deque
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import math
from pathlib import Path
import time
from typing import Any

import numpy as np

from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter
from nav_cap.eval.metrics import EpisodeResult, aggregate_results
from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent


def _route_length(route: np.ndarray) -> float:
    if len(route) < 2:
        return 1.0
    diffs = np.diff(route, axis=0)
    return float(np.sum(np.hypot(diffs[:, 0], diffs[:, 1])))


def run_single_episode(
    episode_id: str,
    *,
    robot_id: str = "go2",
    mode: str = "code-only",
    endpoint: str | None = None,
    method: str | None = None,
    presentation: str | None = None,
    seed: int | None = None,
    ticks: int = 2,
    registry_path: str | None = None,
    vlm_base_url: str | None = None,
    vlm_model: str | None = None,
    max_steps: int = 8000,
    record_failure_slice: bool = True,
) -> EpisodeResult:
    agent = CodeOnlyPolicyAgent(
        mode=mode,
        registry_path=registry_path,
        vlm_base_url=vlm_base_url,
        vlm_model=vlm_model,
    )
    step_ms_list: list[float] = []
    skill_hist: dict[str, int] = {}
    recent_slices: deque[dict[str, Any]] = deque(maxlen=18)

    with CityNavPhysicalAdapter(
        episode=episode_id,
        robot=robot_id,
        endpoint=endpoint,
        method=method,
        presentation=presentation,
        ticks=ticks,
    ) as env:
        obs, info = env.reset(seed=seed)
        route_len = _route_length(obs.route)
        traveled = 0.0
        prev_xy: tuple[float, float] | None = None

        terminated = False
        truncated = False
        steps = 0
        while not (terminated or truncated) and steps < max_steps:
            t0 = time.perf_counter()
            act = agent.act(obs, blocking_vlm=False)
            step_ms_list.append((time.perf_counter() - t0) * 1000.0)

            tele = agent.telemetry(include_arrows=False)
            sname = tele.get("policy", {}).get("active_skill", "unknown")
            skill_hist[sname] = skill_hist.get(sname, 0) + 1
            ego_t = tele.get("ego", {})
            if prev_xy is not None:
                traveled += math.hypot(ego_t.get("x", 0.0) - prev_xy[0], ego_t.get("z", 0.0) - prev_xy[1])
            prev_xy = (ego_t.get("x", 0.0), ego_t.get("z", 0.0))

            if record_failure_slice and (steps % 3 == 0):
                recent_slices.append(
                    {
                        "t": tele.get("sim_time"),
                        "ego": ego_t,
                        "road": tele.get("road"),
                        "traffic": tele.get("traffic"),
                        "skill": sname,
                        "mode_tag": tele.get("policy", {}).get("mode_tag"),
                        "action": tele.get("action"),
                        "agents": tele.get("agents", [])[:5],
                        "groups": tele.get("groups", [])[:3],
                    }
                )

            obs, _, terminated, truncated, info = env.step(act.throttle, act.turn, act.brake)
            steps += 1

        events = info.get("events", [])
        social = info.get("social", {})
        status = str(info.get("status", "failed"))
        reason = str(info.get("reason") or info.get("trainingTermination") or "unknown")
        success = (status == "success") and not any(e.get("critical") for e in events)
        viol_counts: dict[str, int] = {}
        crit_cnt = 0
        for ev in events:
            code = str(ev.get("code", "unknown"))
            viol_counts[code] = viol_counts.get(code, 0) + 1
            if ev.get("critical"):
                crit_cnt += 1

        spl = (route_len / max(route_len, traveled)) if success else 0.0
        vlm_stats = agent.perception.vlm_oracle.stats()
        fb_pct = agent.telemetry().get("fallback_rate_pct", 0.0)

        return EpisodeResult(
            episode_id=episode_id,
            robot_id=robot_id,
            mode=mode,
            status=status,
            reason=reason,
            success=success,
            score=float(info.get("score", 0.0)),
            sim_time_s=float(steps * env._step_dt),
            steps=steps,
            spl=round(spl, 4),
            critical_violations=crit_cnt,
            violation_counts=viol_counts,
            personal_space_ps=float(social.get("personalSpacePersonSeconds", 0.0)),
            group_intrusions=int(social.get("groupIntrusions", 0)),
            near_misses=int(social.get("nearMisses", 0)),
            pedestrian_contacts=int(social.get("pedestrianContacts", 0)),
            min_clearance_m=social.get("minimumSurfaceClearance"),
            min_ttc_s=social.get("minimumTtc"),
            mean_abs_accel=float(social.get("meanAbsoluteAcceleration", 0.0)),
            mean_abs_jerk=float(social.get("meanAbsoluteJerk", 0.0)),
            mean_step_ms=round(float(np.mean(step_ms_list)) if step_ms_list else 0.0, 2),
            p95_step_ms=round(float(np.percentile(step_ms_list, 95)) if step_ms_list else 0.0, 2),
            vlm_calls=int(vlm_stats.get("vlm_calls", 0)),
            vlm_call_rate_pct=float(vlm_stats.get("vlm_call_rate_pct", 0.0)),
            fallback_rate_pct=float(fb_pct),
            active_skill_histogram=skill_hist,
            presentation=info.get("presentation"),
            failure_slice=[] if success else list(recent_slices)[-12:],
        )


def _worker_star(kwargs: dict[str, Any]) -> EpisodeResult:
    return run_single_episode(**kwargs)


def run_episodes_batch(
    episode_ids: list[str],
    *,
    robot_id: str = "go2",
    mode: str = "code-only",
    endpoint: str | None = None,
    method: str | None = None,
    presentation: str | None = None,
    seed: int | None = 1729,
    ticks: int = 2,
    registry_path: str | None = None,
    vlm_base_url: str | None = None,
    vlm_model: str | None = None,
    workers: int = 6,
) -> tuple[list[EpisodeResult], dict[str, Any]]:
    """Run multiple episodes (sequential when UE5 rendered endpoint is shared, parallel otherwise)."""
    jobs = [
        {
            "episode_id": eid,
            "robot_id": robot_id,
            "mode": mode,
            "endpoint": endpoint,
            "method": method,
            "presentation": presentation,
            "seed": seed,
            "ticks": ticks,
            "registry_path": registry_path,
            "vlm_base_url": vlm_base_url,
            "vlm_model": vlm_model,
        }
        for eid in episode_ids
    ]

    results: list[EpisodeResult] = []
    # Rendered UE5 server processes requests serially on 1 GPU; avoid contention
    if endpoint or workers <= 1 or len(jobs) <= 1:
        for i, job in enumerate(jobs, 1):
            r = run_single_episode(**job)
            results.append(r)
            print(
                f"  [{i}/{len(jobs)}] {r.episode_id}: ok={r.success} score={r.score:.1f} "
                f"spl={r.spl:.3f} jerk={r.mean_abs_jerk:.2f} ps={r.personal_space_ps:.2f} "
                f"steps={r.steps} vlm={r.vlm_calls} viol={r.violation_counts}",
                flush=True,
            )
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
            futs = {pool.submit(_worker_star, j): j["episode_id"] for j in jobs}
            for fut in as_completed(futs):
                results.append(fut.result())
        # Keep deterministic episode ordering
        order = {eid: i for i, eid in enumerate(episode_ids)}
        results.sort(key=lambda r: order.get(r.episode_id, 0))

    summary = aggregate_results(results)
    return results, summary


def load_manifest_episodes(
    project_root: Path,
    *,
    split: str = "val",
    category: str = "social",
    limit: int | None = None,
    prefix: str = "",
) -> list[str]:
    manifest = json.loads((project_root / "benchmark" / "episodes.json").read_text(encoding="utf-8"))
    if category == "social":
        pool = manifest.get("socialEpisodes", [])
    elif category == "challenge":
        pool = manifest.get("challenges", [])
    elif category == "all":
        pool = manifest.get("episodes", []) + manifest.get("socialEpisodes", []) + manifest.get("challenges", [])
    else:
        pool = manifest.get("episodes", [])

    split_norm = "validation" if split == "val" else split
    filtered = [
        e["id"]
        for e in pool
        if (split == "all" or e.get("split") == split_norm)
        and (not prefix or e["id"].startswith(prefix))
    ]
    if limit is not None and limit > 0:
        if len(filtered) > limit:
            idx = np.linspace(0, len(filtered) - 1, limit, dtype=int)
            filtered = [filtered[i] for i in idx]
    return filtered
