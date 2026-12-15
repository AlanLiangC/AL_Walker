"""High-Efficiency Multi-GPU / Multi-Worker Benchmark Orchestrator for CityNav v5 (Track A/B/C).

Features:
  - Supports ALL 19+ methods: CoaP (`coap`, `coap-headless`, `coap-rare-vlm`),
    Classic (`pure-pursuit`, `dwa`, `orca`, `mppi`),
    Point-Goal (`flowpilot`, `citywalker`, `mbra`, `s2e-bc`, `x-navdp`, `socialnav`),
    Image-Goal (`gnm`, `vint`, `nomad` with auto goal-image capture),
    VLA / Agent-as-Policy (`vlm-agent`, `vlm-skill-agent`, `llm-agent`, `vlm-waypoints`, `navgpt3-vla`, `navharness`).
  - Persistent in-process model weights across episodes per worker (zero repeated checkpoint reload!).
  - Scene-grouped / backend-sorted sharding to minimize CARLA native map reloads.
  - Atomic per-episode resume (`--resume`) and automatic unified leaderboard generation via
    `nav_cap.eval.benchmark_metrics`.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import ExitStack, nullcontext
import hashlib
from itertools import chain
import json
from multiprocessing import get_context
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nav_cap.eval.benchmark_metrics import (
    build_full_report,
    load_manifest_catalog,
    load_records_from_path,
    render_latex_leaderboard,
    render_markdown_leaderboard,
)
from nav_cap.eval.episode_trace import EpisodeTrace
from scripts.benchmark_sources import policy_fingerprint


HEADLESS_METHODS = {"pure-pursuit", "dwa", "orca", "mppi", "coap-headless", "llm-agent"}
VLM_METHODS = {"vlm-agent", "vlm-skill-agent", "llm-agent", "vlm-waypoints", "navharness", "coap-rare-vlm"}
COAP_METHODS = {"coap", "coap-headless", "coap-rare-vlm"}
IMAGE_GOAL_METHODS = {"gnm", "vint", "nomad"}

_episode_queue = None


def _init_episode_queue(queue) -> None:
    global _episode_queue
    _episode_queue = queue

# Canonical per-method control ticks (20 Hz / ticks) & recommended default track
METHOD_DEFAULTS: dict[str, dict[str, Any]] = {
    "coap":            {"ticks": 2, "default_track": "auto",    "needs_render": True,  "needs_gpu": True},
    "coap-headless":   {"ticks": 2, "default_track": "auto",    "needs_render": False, "needs_gpu": False},
    "coap-rare-vlm":   {"ticks": 2, "default_track": "auto",    "needs_render": True,  "needs_gpu": True},
    "pure-pursuit":    {"ticks": 2, "default_track": "auto",    "needs_render": False, "needs_gpu": False},
    "dwa":             {"ticks": 2, "default_track": "auto",    "needs_render": False, "needs_gpu": False},
    "orca":            {"ticks": 2, "default_track": "auto",    "needs_render": False, "needs_gpu": False},
    "mppi":            {"ticks": 2, "default_track": "auto",    "needs_render": False, "needs_gpu": False},
    "flowpilot":       {"ticks": 1, "default_track": "track-a", "needs_render": True,  "needs_gpu": True},
    "citywalker":      {"ticks": 4, "default_track": "track-a", "needs_render": True,  "needs_gpu": True},
    "mbra":            {"ticks": 4, "default_track": "track-a", "needs_render": True,  "needs_gpu": True},
    "s2e-bc":          {"ticks": 4, "default_track": "track-a", "needs_render": True,  "needs_gpu": True},
    "x-navdp":         {"ticks": 2, "default_track": "track-a", "needs_render": True,  "needs_gpu": True},
    "socialnav":       {"ticks": 4, "default_track": "track-a", "needs_render": True,  "needs_gpu": True},
    "navgpt3-vla":     {"ticks": 4, "default_track": "track-b", "needs_render": True,  "needs_gpu": True},
    "gnm":             {"ticks": 5, "default_track": "track-c", "needs_render": True,  "needs_gpu": True},
    "vint":            {"ticks": 5, "default_track": "track-c", "needs_render": True,  "needs_gpu": True},
    "nomad":           {"ticks": 5, "default_track": "track-c", "needs_render": True,  "needs_gpu": True},
    "vlm-agent":       {"ticks": 2, "default_track": "auto",    "needs_render": True,  "needs_gpu": False},
    "vlm-skill-agent": {"ticks": 2, "default_track": "auto",    "needs_render": True,  "needs_gpu": False},
    "llm-agent":       {"ticks": 2, "default_track": "auto",    "needs_render": False, "needs_gpu": False},
    "vlm-waypoints":   {"ticks": 2, "default_track": "auto",    "needs_render": True,  "needs_gpu": False},
    "navharness":      {"ticks": 2, "default_track": "auto",    "needs_render": True,  "needs_gpu": False},
}


def coap_source_sha256(previous: str | None = None) -> str:
    """Fingerprint the policy and installed skill registry for this run."""
    policy_dir = ROOT / "nav_cap"
    return policy_fingerprint(policy_dir, chain(policy_dir.rglob("*.py"), policy_dir.rglob("*.json")), previous)


def select_episodes(split: str, ids_csv: str, limit: int, backend: str) -> list[dict[str, Any]]:
    manifest = json.loads((ROOT / "benchmark" / "episodes.json").read_text(encoding="utf-8"))
    if ids_csv:
        want = [x.strip() for x in ids_csv.split(",") if x.strip()]
        cat = {e["id"]: e for k in ("episodes", "challenges", "socialEpisodes") for e in manifest.get(k, [])}
        eps = [cat[i] for i in want if i in cat]
    else:
        eps = [e for e in manifest["episodes"] if e.get("split") == split]
    if backend != "all":
        eps = [e for e in eps if e.get("backend") == backend]
    if limit > 0:
        eps = eps[:limit]
    # Group by (backend, sceneId) so CARLA native map reloads are minimized!
    eps.sort(key=lambda e: (0 if e.get("backend") == "native" else 1, e.get("sceneId", ""), e["id"]))
    return eps


def partition_episodes_scene_aware(eps: list[dict[str, Any]], n_shards: int) -> list[list[dict[str, Any]]]:
    """Balanced scene-coherent sharding: keeps same CARLA map together to minimize map reloads."""
    if n_shards <= 1:
        return [eps]
    by_scene: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in eps:
        key = f"{e.get('backend','syn')}::{e.get('sceneId','')}" if e.get("backend") == "native" else f"syn::{e.get('family','')}"
        by_scene[key].append(e)
    groups = sorted(by_scene.values(), key=lambda g: -len(g))
    shards: list[list[dict[str, Any]]] = [[] for _ in range(n_shards)]
    # Greedy bin-packing for balanced shard sizes while keeping native maps intact where possible
    for grp in groups:
        if len(grp) > max(4, len(eps) // n_shards + 4):
            # Split very large scene groups across least-loaded shards
            chunk_sz = max(1, (len(grp) + n_shards - 1) // n_shards)
            for i in range(0, len(grp), chunk_sz):
                idx = min(range(n_shards), key=lambda s: len(shards[s]))
                shards[idx].extend(grp[i : i + chunk_sz])
        else:
            idx = min(range(n_shards), key=lambda s: len(shards[s]))
            shards[idx].extend(grp)
    return [s for s in shards if s]


def partition_rendered_work(
    eps: list[dict[str, Any]], n_workers: int,
) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    """Balance native map time budgets, then let every worker pull from the UE5 queue."""
    n_workers = min(n_workers, len(eps))
    if n_workers <= 1:
        return [eps], []

    def cost(ep):
        return max(1, ep.get("maxSeconds", 1))

    maps = defaultdict(list)
    synthetic = []
    for ep in eps:
        if ep.get("backend") == "native":
            maps[ep.get("sceneId")].append(ep)
        else:
            synthetic.append(ep)

    # Keep at least one worker free for UE5. Split a long map across
    # independent renderers if it would outlast the average worker budget.
    groups = list(maps.values())
    budgets = [sum(map(cost, group)) for group in groups]
    counts = [1] * len(groups)
    limit = n_workers - bool(synthetic)
    target = sum(map(cost, eps)) / n_workers
    while sum(counts) < limit:
        available = [i for i, group in enumerate(groups) if counts[i] < len(group)]
        if not available:
            break
        i = max(available, key=lambda j: budgets[j] / counts[j])
        if budgets[i] <= target * counts[i] and sum(counts) + len(synthetic) >= n_workers:
            break
        counts[i] += 1

    shards = [[] for _ in range(n_workers)]
    loads = [0] * n_workers
    for i in sorted(range(len(groups)), key=budgets.__getitem__, reverse=True):
        slots = sorted(range(limit), key=loads.__getitem__)[:counts[i]]
        for ep in sorted(groups[i], key=cost, reverse=True):
            slot = min(slots, key=loads.__getitem__)
            shards[slot].append(ep)
            loads[slot] += cost(ep)
    return shards, synthetic


def _run_coap_episode(
    ep: dict[str, Any],
    out_dir: Path,
    *,
    method: str,
    robot: str,
    endpoint: str | None,
    vlm_url: str | None,
    vlm_model: str,
    ticks: int,
    track: str,
    clock_mode: str,
    deadlock_s: float,
    max_steps: int,
    exact_pose: bool,
    vision_gpu: int,
    coap_config: dict[str, Any],
    record_trace: bool,
    agent_cache: dict[str, Any],
    resources: ExitStack,
    presentation: str | None = None,
) -> dict[str, Any]:
    os.environ["COAP_VISION_GPU"] = str(vision_gpu)
    from nav_cap.adapters.citynav_adapter import DEFAULT_SENSOR_SUITE, CityNavPhysicalAdapter
    from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent
    from nav_cap.eval.metrics import EpisodeResult, MovementWatchdog
    from nav_cap.types import ActionCommand

    eid = ep["id"]
    ep_dir = out_dir / eid
    done_flag = ep_dir / ".done"
    if done_flag.is_file() and (ep_dir / "result.json").is_file():
        return {"episode_id": eid, "skipped": True}

    if "agent" not in agent_cache:
        mode_str = "code+rare-vlm" if method == "coap-rare-vlm" else "code-only"
        ag = CodeOnlyPolicyAgent(coap_config, mode=mode_str)
        if endpoint is None or method == "coap-headless":
            ag.perception.vision_skill.enabled = False
        else:
            ag.perception.vision_skill.async_mode = False
        if mode_str == "code+rare-vlm" and vlm_url:
            ag.perception.vlm_oracle.base_url = vlm_url.rstrip("/")
            ag.perception.vlm_oracle.model = vlm_model
        agent_cache["agent"] = ag
    agent = agent_cache["agent"]
    agent.reset(seed=ep["seed"])

    if exact_pose:
        sensors = [dict(s) for s in DEFAULT_SENSOR_SUITE]
    else:
        sensors = [
            dict(s) if s["type"] not in {"imu", "gps"} else {"id": s["id"], "type": s["type"]}
            for s in DEFAULT_SENSOR_SUITE
        ]

    track_override = None if track == "auto" else track
    t0 = time.perf_counter()
    times_ms: list[float] = []
    path_len = 0.0
    prev_xy = None
    reversals = yaw_flips = 0
    prev_thr = prev_trn = 0
    cells: Counter[tuple[int, int]] = Counter()
    last_rem = float(ep.get("length", 50.0))
    watchdog = MovementWatchdog(deadlock_s)
    deadlocked = False
    delay_ticks_total = 0
    prior_action = ActionCommand(throttle=0.0, turn=0.0, brake=True)
    traffic_counts: Counter[str] = Counter()
    shield_counts: Counter[str] = Counter()
    skill_counts: Counter[str] = Counter()
    sensor_counts: Counter[str] = Counter()
    render_wait_s = 0.0
    env = agent_cache.get("environment")
    if env is None:
        env = resources.enter_context(CityNavPhysicalAdapter(
            episode=eid, robot=robot, endpoint=None if method == "coap-headless" else endpoint,
            ticks=ticks, sensors=sensors, terminate_on_critical=True,
            native_sensors=bool(endpoint and method != "coap-headless"), eval_track=track_override,
            presentation=presentation,
        ))
        agent_cache["environment"] = env
    obs, info = env.reset(episode=eid, seed=ep["seed"])
    presentation = info.get("presentation")
    route_len = float(info.get("referenceLengthM", ep.get("length", 50.0)))
    done = False
    with EpisodeTrace.record(ep_dir) if record_trace else nullcontext() as trace:
        for step in range(1, max_steps + 1):
            ts = time.perf_counter()
            act = agent.act(obs, blocking_vlm=False)
            compute_s = time.perf_counter() - ts
            times_ms.append(compute_s * 1000.0)
            w = agent._last_world
            if trace is not None:
                trace.decision(step, obs, agent, act, env.last_rgb_jpeg if (step - 1) % 100 == 0 else None)
            xy = (w.ego.x, w.ego.z)
            if prev_xy is not None:
                path_len += float(((xy[0] - prev_xy[0]) ** 2 + (xy[1] - prev_xy[1]) ** 2) ** 0.5)
            prev_xy = xy
            last_rem = float(w.goal.remaining_route_m)
            cells[(int(round(xy[0] / 0.5)), int(round(xy[1] / 0.5)))] += 1
            traffic_counts[f"{w.traffic.state}/{w.traffic.source}"] += 1
            if act.shield_triggered:
                shield_counts[act.shield_reason.split("(", 1)[0]] += 1
            skill_counts.update(agent._last_fired_skills)
            sensor_counts["rgb"] += obs.rgb is not None
            sensor_counts["depth"] += obs.depth is not None
            sensor_counts["lidar"] += obs.lidar_valid
            if watchdog.expired(xy, obs.sim_time):
                deadlocked = done = True
                break
            if clock_mode == "realtime" and compute_s > obs.step_dt:
                delay = min(60, max(1, int(round((compute_s - obs.step_dt) / 0.05))))
                delay_ticks_total += delay
                obs, _, term, trunc, info = env.step(
                    prior_action.throttle, prior_action.turn, prior_action.brake, render=False, ticks=delay,
                )
                done = term or trunc or info.get("status") != "running"
                if done:
                    break
            thr_s = 1 if act.throttle > 0.05 else (-1 if act.throttle < -0.05 else 0)
            if thr_s and prev_thr and thr_s != prev_thr:
                reversals += 1
            if thr_s:
                prev_thr = thr_s
            trn_s = 1 if act.turn > 0.25 else (-1 if act.turn < -0.25 else 0)
            if trn_s and prev_trn and trn_s != prev_trn:
                yaw_flips += 1
            if trn_s:
                prev_trn = trn_s
            step_started = time.perf_counter()
            obs, _, term, trunc, info = env.step(act.throttle, act.turn, act.brake)
            render_wait_s += time.perf_counter() - step_started
            prior_action = act
            done = term or trunc or info.get("status") != "running"
            if done:
                break
        reason = "deadlock-timeout" if deadlocked else info.get("reason") or info.get("trainingTermination") or "step-limit"
        if trace is not None:
            trace.terminal(len(times_ms), info, reason, env.last_rgb_jpeg)
    tele = agent.telemetry(include_arrows=False)

    last_rem = float(info.get("referenceRemainingM", last_rem))
    path_len = float(info.get("distanceTraveledM", path_len))
    events = info.get("events", [])
    social = info.get("social", {})
    crit_n = sum(bool(e.get("critical")) for e in events)
    success = (info.get("status") == "success") and (crit_n == 0)
    revisit_pct = round(sum(v - 1 for v in cells.values() if v > 8) / max(1, len(times_ms)) * 100.0, 2)
    progress = round(max(0.0, min(1.0, 1.0 - last_rem / max(1.0, route_len))), 4)
    vlm_calls = int((tele.get("vlm") or {}).get("vlm_calls", 0))

    res = EpisodeResult(
        episode_id=eid,
        robot_id=robot,
        mode=method,
        status="failed" if deadlocked else str(info.get("status", "failed")),
        reason=str(reason),
        success=success,
        score=float(info.get("score", 0.0)),
        sim_time_s=float(info.get("simTick", 0)) * 0.05,
        steps=len(times_ms),
        spl=round(route_len / max(route_len, path_len, 1e-6), 4) if success else 0.0,
        critical_violations=crit_n,
        violation_counts=dict(Counter(e["code"] for e in events)),
        personal_space_ps=float(social.get("personalSpacePersonSeconds", 0.0)),
        group_intrusions=int(social.get("groupIntrusions", 0)),
        near_misses=int(social.get("nearMisses", 0)),
        pedestrian_contacts=int(social.get("pedestrianContacts", 0)),
        min_clearance_m=social.get("minimumSurfaceClearance"),
        min_ttc_s=social.get("minimumTtc"),
        mean_abs_accel=float(social.get("meanAbsoluteAcceleration", 0.0)),
        mean_abs_jerk=float(social.get("meanAbsoluteJerk", 0.0)),
        mean_step_ms=round(sum(times_ms) / max(1, len(times_ms)), 2),
        p95_step_ms=round(sorted(times_ms)[int(0.95 * (len(times_ms) - 1))], 2) if times_ms else 0.0,
        vlm_calls=vlm_calls,
        vlm_call_rate_pct=round(100.0 * vlm_calls / max(1, len(times_ms)), 3),
        active_skill_histogram=dict(skill_counts),
        presentation=presentation,
    )
    ep_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "result": res.to_dict(),
        "seed": ep["seed"],
        "planner_seed": ep["seed"],
        "registry_version": agent.registry.version,
        "clock_mode": clock_mode,
        "delay_ticks_total": delay_ticks_total,
        "deadlock_s": deadlock_s,
        "render_method": env.method if env.endpoint else None,
        "sensor_frames": dict(sensor_counts),
        "traffic_frames": dict(traffic_counts),
        "shield_frames": dict(shield_counts),
        "environment_step_s": round(render_wait_s, 2),
        "last_ego": tele.get("ego", {}),
        "last_traffic": tele.get("traffic", {}),
        "eval_track": obs.eval_track,
        "guidance_level": obs.guidance_level,
        "corridor_width_m": obs.corridor_width_m,
        "route_length_m": round(route_len, 2),
        "remaining_m": round(last_rem, 2),
        "progress": progress,
        "path_length_m": round(path_len, 2),
        "reversals": reversals,
        "yaw_flips": yaw_flips,
        "revisit_pct": revisit_pct,
        "wall_s": round(time.perf_counter() - t0, 2),
        "completed": done,
        "events": events,
    }
    tmp = ep_dir / "result.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(ep_dir / "result.json")
    done_flag.write_text("ok\n", encoding="utf-8")
    return {"episode_id": eid, "success": success, "score": res.score, "reason": reason, "wall_s": payload["wall_s"]}


def _run_shard(shard_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Worker process executing one shard of episodes with persistent in-memory model weights."""
    method = shard_cfg["method"]
    queue = _episode_queue if shard_cfg["pull_episodes"] else None
    initial_episodes = shard_cfg["episodes"]
    eps = chain(initial_episodes, iter(queue.get, None)) if queue is not None else initial_episodes
    workload = "queue" if queue is not None else str(len(initial_episodes))
    out_dir = Path(shard_cfg["out_dir"])
    device = shard_cfg["device"]
    endpoint = shard_cfg["endpoint"]
    vlm_url = shard_cfg["vlm_url"]
    vlm_model = shard_cfg["vlm_model"]
    vlm_interval = shard_cfg["vlm_interval"]
    robot = shard_cfg["robot"]
    ticks = shard_cfg["ticks"]
    track = shard_cfg["track"]
    clock_mode = shard_cfg["clock_mode"]
    max_steps = shard_cfg["max_steps"]
    shield = shard_cfg["shield"]
    exact_pose = shard_cfg["exact_pose"]
    vision_gpu = shard_cfg["vision_gpu"]
    shard_id = shard_cfg["shard_id"]

    results = []
    if method in COAP_METHODS:
        cache: dict[str, Any] = {}
        with ExitStack() as resources:
            for idx, ep in enumerate(eps, 1):
                r = _run_coap_episode(
                    ep, out_dir, method=method, robot=robot, endpoint=endpoint,
                    vlm_url=vlm_url, vlm_model=vlm_model, ticks=ticks, track=track,
                    clock_mode=clock_mode, deadlock_s=shard_cfg["deadlock_s"],
                    max_steps=max_steps, exact_pose=exact_pose, vision_gpu=vision_gpu,
                    coap_config=shard_cfg["coap_config"], record_trace=shard_cfg["record_trace"],
                    agent_cache=cache, resources=resources, presentation=shard_cfg["presentation"],
                )
                results.append(r)
                if not r.get("skipped"):
                    print(
                        f"[shard {shard_id:02d} {idx}/{workload}] {method} {ep['id']} -> "
                        f"{'SUCC' if r['success'] else r['reason']} sc={r['score']:.1f} ({r['wall_s']:.1f}s)",
                        flush=True,
                    )
        return results

    if method == "navharness":
        import requests
        from nav_baselines.vlm_agent import resolve_served_model
        with requests.Session() as _s:
            _s.trust_env = False
            resolved_m = resolve_served_model(_s, vlm_url, vlm_model)
        for idx, ep in enumerate(eps, 1):
            eid = ep["id"]
            ep_dir = out_dir / eid
            if (ep_dir / ".done").is_file():
                results.append({"episode_id": eid, "skipped": True})
                continue
            cmd = [
                "bash", str(ROOT / "scripts" / "run_navharness.sh"),
                "--episode", eid, "--endpoint", endpoint,
                "--vlm-url", vlm_url, "--model", resolved_m,
                "--max-turns", str(min(40, max(8, max_steps // 10))),
                "--output", str(ep_dir),
            ]
            t0 = time.perf_counter()
            proc = subprocess.run(cmd, capture_output=True, text=True)
            ok = proc.returncode == 0
            if ok:
                (ep_dir / ".done").write_text("ok\n", encoding="utf-8")
            results.append({"episode_id": eid, "ok": ok, "wall_s": round(time.perf_counter() - t0, 1)})
            print(f"[shard {shard_id:02d} {idx}/{workload}] navharness {eid} ok={ok}", flush=True)
        return results

    # Standard nav_baselines runner with PERSISTENT GPU-resident policy weights across shard!
    from nav_baselines.runner import run_episode

    eden_root = Path(os.environ.get("CITYNAV_EDEN_ROOT", ROOT / ".eden"))
    runtime_dir = eden_root / "baselines"
    can_reuse = method in {
        "pure-pursuit", "dwa", "orca", "mppi",
        "flowpilot", "citywalker", "mbra", "s2e-bc", "x-navdp", "socialnav",
        "navgpt3-vla", "gnm", "vint", "nomad",
        "vlm-waypoints", "vlm-agent", "vlm-skill-agent", "llm-agent",
    }
    policy_holder: dict[str, Any] = {}

    try:
        for idx, ep in enumerate(eps, 1):
            eid = ep["id"]
            ep_dir = out_dir / eid
            if (ep_dir / ".done").is_file() and (ep_dir / "result.json").is_file():
                results.append({"episode_id": eid, "skipped": True})
                continue
            if ep_dir.exists():
                import shutil
                shutil.rmtree(ep_dir, ignore_errors=True)

            goal_images: list[Path] = []
            if method in IMAGE_GOAL_METHODS:
                ref_dir = out_dir / "_goal_refs" / eid
                if not list(ref_dir.glob("*.jpg")):
                    ref_dir.mkdir(parents=True, exist_ok=True)
                    subprocess.run(
                        ["node", str(ROOT / "nav_baselines" / "capture_goal_images.mjs"), eid, endpoint, str(ref_dir), "5"],
                        check=True,
                        capture_output=True,
                    )
                goal_images = sorted(ref_dir.glob("*.jpg"))

            ns = argparse.Namespace(
                policy=method,
                robot=robot,
                endpoint=endpoint if METHOD_DEFAULTS[method]["needs_render"] else None,
                ticks=ticks,
                seed=ep["seed"],
                max_steps=max_steps,
                deadlock_s=shard_cfg["deadlock_s"],
                shield=shield,
                track=track,
                clock_mode=clock_mode,
                exact_pose=exact_pose,
                record_video=False,
                runtime=runtime_dir,
                output=out_dir,
                vlm_url=vlm_url,
                vlm_model=vlm_model,
                vlm_interval=vlm_interval,
                goal_image=goal_images,
                instruction=None,
                device=device,
            )
            try:
                t0 = time.perf_counter()
                res = run_episode(ns, eid, ep["seed"], ep_dir, policy_holder=policy_holder if can_reuse else None)
                (ep_dir / ".done").write_text("ok\n", encoding="utf-8")
                wall_s = round(time.perf_counter() - t0, 1)
                results.append({"episode_id": eid, "success": res.success, "score": res.score, "reason": res.reason, "wall_s": wall_s})
                print(
                    f"[shard {shard_id:02d} {idx}/{workload}] {method} {eid} -> "
                    f"{'SUCC' if res.success else res.reason} sc={res.score:.1f} stp={res.steps} ({wall_s:.1f}s)",
                    flush=True,
                )
            except Exception as exc:
                print(f"[shard {shard_id:02d} {idx}/{workload}] ERROR {method} {eid}: {exc}", flush=True)
                results.append({"episode_id": eid, "error": str(exc)})
    finally:
        cached_pol = policy_holder.get("policy")
        if cached_pol is not None and hasattr(cached_pol, "close"):
            try:
                cached_pol.close()
            except Exception:
                pass
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--method", required=True, choices=sorted(METHOD_DEFAULTS.keys()))
    ap.add_argument("--coap-config", type=Path, help="Global YAML overrides for the CoaP policy configuration")
    ap.add_argument("--record-trace", action="store_true", help="Save each CoaP decision and sampled RGB frames")
    ap.add_argument("--split", default="test", choices=("train", "validation", "test"))
    ap.add_argument("--ids", default="", help="Optional comma-separated explicit episode IDs")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--backend", default="all", choices=("all", "native", "synthetic"))
    ap.add_argument("--track", default="", help="Override track (auto|track-a|track-b|track-c); empty uses method default")
    ap.add_argument("--robot", default="go2", choices=("go2", "b2", "g1"))
    ap.add_argument("--ticks", type=int, default=0, help="0 = canonical method default")
    ap.add_argument("--max-steps", type=int, default=6000)
    ap.add_argument("--deadlock-seconds", type=float, default=0.0,
                    help="Shared optional cutoff for remaining within 0.5 m (0 = disabled)")
    ap.add_argument("--clock-mode", default="step-locked", choices=("step-locked", "realtime"))
    ap.add_argument("--shield", action="store_true")
    ap.add_argument("--no-exact-pose", action="store_true")
    ap.add_argument("--presentation", choices=("cinematic", "standard"),
                    help="Require this lighting mode for every rendered CoaP observation")
    ap.add_argument("--render-urls", default="", help="Comma-separated render server URLs")
    ap.add_argument("--render-queue", action="store_true",
                    help="Share synthetic CoaP work after each worker's assigned CARLA scenes")
    ap.add_argument("--devices", default="cpu", help="Comma-separated policy devices (e.g. cuda:0,cuda:1)")
    ap.add_argument("--vlm-urls", default="", help="Comma-separated local OpenAI-compatible vLLM URLs")
    ap.add_argument("--vlm-model", default="auto")
    ap.add_argument("--vlm-interval", type=float, default=0.8)
    ap.add_argument("--workers", type=int, default=1, help="Total parallel worker shards")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.max_steps < 1 or not 0 <= args.deadlock_seconds < float("inf"):
        ap.error("--max-steps must be positive and --deadlock-seconds nonnegative and finite")
    if args.presentation and args.method not in {"coap", "coap-rare-vlm"}:
        ap.error("--presentation requires rendered CoaP")
    if args.render_queue and args.method not in {"coap", "coap-rare-vlm"}:
        ap.error("--render-queue requires coap or coap-rare-vlm")
    if args.coap_config is not None and args.method not in COAP_METHODS:
        ap.error("--coap-config requires a CoaP method")
    if args.record_trace and args.method not in COAP_METHODS:
        ap.error("--record-trace requires a CoaP method")
    coap_config = {}
    if args.method in COAP_METHODS:
        import yaml
        from nav_cap.harness.policy_engine import load_config

        coap_config = load_config()
        if args.coap_config is not None:
            try:
                overrides = yaml.safe_load(args.coap_config.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError) as exc:
                ap.error(f"cannot load {args.coap_config}: {exc}")
            if not isinstance(overrides, dict) or any(not isinstance(v, dict) for v in overrides.values()):
                ap.error("--coap-config must give a mapping of policy sections to setting mappings")
            if "track_overrides" in overrides:
                ap.error("--coap-config accepts one global policy configuration for all tracks")
            for section, values in overrides.items():
                coap_config[section] = {**coap_config.get(section, {}), **values}

    meta = METHOD_DEFAULTS[args.method]
    ticks = args.ticks if args.ticks > 0 else meta["ticks"]
    track = args.track if args.track else meta["default_track"]
    eps = select_episodes(args.split, args.ids, args.limit, args.backend)
    if not eps:
        raise SystemExit("No episodes matched selection!")

    render_urls = [u.strip() for u in args.render_urls.split(",") if u.strip()]
    devices = [d.strip() for d in args.devices.split(",") if d.strip()] or ["cpu"]
    vlm_urls = [u.strip() for u in args.vlm_urls.split(",") if u.strip()]
    if meta["needs_render"] and not render_urls:
        ap.error(f"{args.method} requires --render-urls")

    args.output.mkdir(parents=True, exist_ok=True)
    protocol_path = args.output / "_protocol.json"
    previous = json.loads(protocol_path.read_text(encoding="utf-8")) if protocol_path.exists() else None
    protocol = {
        "method": args.method, "split": args.split, "track": track, "robot": args.robot,
        "ticks": ticks, "max_steps": args.max_steps, "clock_mode": args.clock_mode,
        "deadlock_seconds": args.deadlock_seconds, "shield": args.shield,
        "exact_pose": not args.no_exact_pose,
        "manifest_sha256": hashlib.sha256((ROOT / "benchmark" / "episodes.json").read_bytes()).hexdigest(),
    }
    if args.method in VLM_METHODS:
        protocol.update(vlm_model=args.vlm_model, vlm_interval=args.vlm_interval)
    if args.method in COAP_METHODS:
        from nav_cap import COAP_VERSION

        config_bytes = yaml.safe_dump(coap_config, sort_keys=True).encode("utf-8")
        protocol["coap_config_sha256"] = hashlib.sha256(config_bytes).hexdigest()
        # Record the simulation separately from the policy. Never mix saved
        # pre-fix crowd trajectories with a run using a different motion model.
        sim = hashlib.sha256()
        for name in ("src/engine.mjs", "src/social-navigation.mjs", "src/social-metrics.mjs",
                     "src/urban-traffic.mjs", "tools/social/worker.mjs"):
            sim.update(hashlib.sha256((ROOT / name).read_bytes()).digest())
        protocol["simulation_sha256"] = sim.hexdigest()
        if args.method != "coap-headless":
            protocol["presentation"] = args.presentation or "renderer-default"
        # Historical v36 results already record their effective config and predate this field.
        if COAP_VERSION != 36:
            protocol["coap_version"] = COAP_VERSION
            protocol["coap_source_sha256"] = coap_source_sha256((previous or {}).get("coap_source_sha256"))
    if args.record_trace:
        protocol["record_trace"] = True
    if previous is not None:
        changes = sorted(key for key in protocol.keys() | previous.keys() if protocol.get(key) != previous.get(key))
        if changes:
            ap.error(f"{protocol_path} has different {', '.join(changes)}; use a separate --output")
    elif not any(args.output.glob("*/result.json")):
        protocol_path.write_text(json.dumps(protocol, indent=2) + "\n", encoding="utf-8")
    elif args.method in COAP_METHODS:
        ap.error(f"{args.output} has results without a recorded CoaP configuration; use a separate --output")

    # Filter already-completed episodes BEFORE sharding so 24h-cutoff resumes
    # re-balance remaining episodes evenly across all GPUs and skip done methods instantly!
    pending_eps = []
    skipped_n = 0
    for ep in eps:
        ep_dir = args.output / ep["id"]
        if (ep_dir / ".done").is_file() and (ep_dir / "result.json").is_file():
            skipped_n += 1
        else:
            pending_eps.append(ep)

    if not pending_eps:
        print(
            f"=== Orchestrator: method={args.method} split={args.split} — "
            f"ALL {len(eps)}/{len(eps)} episodes already complete (.done), skipping execution ===",
            flush=True,
        )
    else:
        n_workers = max(1, min(args.workers, len(pending_eps)))
        if meta["needs_render"]:
            n_workers = min(n_workers, len(render_urls))
        queued_eps = []
        if args.method in HEADLESS_METHODS and n_workers > 1:
            shards = [[] for _ in range(n_workers)]
            queued_eps = pending_eps
        elif args.render_queue:
            shards, queued_eps = partition_rendered_work(pending_eps, n_workers)
        else:
            shards = partition_episodes_scene_aware(pending_eps, n_workers)
        print(
            f"=== Orchestrator: method={args.method} split={args.split} "
            f"pending={len(pending_eps)}/{len(eps)} (resumed_skip={skipped_n}) "
            f"track={track} ticks={ticks} workers={len(shards)} queued={len(queued_eps)} devices={devices} ===",
            flush=True,
        )

        shard_cfgs = []
        for i, shard_eps in enumerate(shards):
            dev = devices[i % len(devices)]
            v_gpu = int(dev.split(":")[1]) if ":" in dev and dev.startswith("cuda") else 0
            shard_cfgs.append({
                "shard_id": i,
                "method": args.method,
                "episodes": shard_eps,
                "pull_episodes": bool(queued_eps),
                "out_dir": str(args.output),
                "device": dev,
                "vision_gpu": v_gpu,
                "endpoint": render_urls[i % len(render_urls)] if render_urls else None,
                "vlm_url": vlm_urls[i % len(vlm_urls)] if vlm_urls else "http://127.0.0.1:8878/v1",
                "vlm_model": args.vlm_model,
                "vlm_interval": args.vlm_interval,
                "robot": args.robot,
                "ticks": ticks,
                "track": track,
                "clock_mode": args.clock_mode,
                "max_steps": args.max_steps,
                "deadlock_s": args.deadlock_seconds,
                "shield": args.shield,
                "exact_pose": not args.no_exact_pose,
                "coap_config": coap_config,
                "record_trace": args.record_trace,
                "presentation": args.presentation,
            })

        t0 = time.perf_counter()
        if len(shard_cfgs) == 1:
            _run_shard(shard_cfgs[0])
        elif queued_eps:
            ctx = get_context()
            queue = ctx.Queue()
            try:
                with ProcessPoolExecutor(max_workers=len(shard_cfgs), mp_context=ctx,
                                         initializer=_init_episode_queue, initargs=(queue,)) as ex:
                    futures = [ex.submit(_run_shard, cfg) for cfg in shard_cfgs]
                    for ep in sorted(queued_eps, key=lambda e: (e.get("maxSeconds", 0), e.get("length", 0)), reverse=True):
                        queue.put(ep)
                    for cfg in shard_cfgs:
                        if cfg["pull_episodes"]:
                            queue.put(None)
                    for future in as_completed(futures):
                        future.result()
            finally:
                # The parent only writes to the pipe. If workers fail before
                # draining it, teardown must still be able to exit.
                queue.cancel_join_thread()
                queue.close()
        else:
            with ProcessPoolExecutor(max_workers=len(shard_cfgs)) as ex:
                for f in as_completed([ex.submit(_run_shard, cfg) for cfg in shard_cfgs]):
                    f.result()
        elapsed = time.perf_counter() - t0
        print(
            f"=== Completed {args.method} ({len(pending_eps)} newly run, {skipped_n} skipped, {len(eps)} total) in {elapsed:.1f}s ===",
            flush=True,
        )

    # Mark method complete ONLY if every target episode has both .done and result.json
    done_total = sum(
        1 for ep in eps
        if (args.output / ep["id"] / ".done").is_file() and (args.output / ep["id"] / "result.json").is_file()
    )
    complete_marker = args.output / f".method_complete_{args.split}_{len(eps)}"
    if done_total == len(eps):
        complete_marker.write_text(f"done={done_total}/{len(eps)}\n", encoding="utf-8")
    elif complete_marker.exists():
        complete_marker.unlink()

    # Auto-generate per-method unified metrics summary
    catalog = load_manifest_catalog()
    grouped = load_records_from_path(args.output, catalog=catalog)
    report = build_full_report(grouped)
    rep_dir = args.output / "_report"
    rep_dir.mkdir(parents=True, exist_ok=True)
    (rep_dir / "benchmark_summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md = render_markdown_leaderboard(report, title=f"CityNav v5 Benchmark — {args.method} ({args.split})")
    (rep_dir / "leaderboard.md").write_text(md, encoding="utf-8")
    (rep_dir / "leaderboard.tex").write_text(render_latex_leaderboard(report), encoding="utf-8")
    print(md, flush=True)
    if done_total != len(eps):
        raise SystemExit(f"{args.method}: only {done_total}/{len(eps)} episodes completed")


if __name__ == "__main__":
    main()
