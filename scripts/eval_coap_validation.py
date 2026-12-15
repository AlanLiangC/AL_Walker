"""Ultra-fast parallel CoaP evaluator over the CityNav v5 validation split (300 episodes).

Runs across 48 CPU workers in headless mode (~20-35s for all 300 validation episodes)
or sequential/multi-worker in live UE5/CARLA RGB-D rendered mode, producing a detailed
per-failure, per-guidance, per-difficulty, per-family breakdown JSON + report.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nav_cap.adapters.citynav_adapter import CityNavPhysicalAdapter
from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent


def _eval_one(args_tuple: tuple[dict[str, Any], str | None, int, bool, str, str | None, str | None]) -> dict[str, Any]:
    ep, endpoint, ticks, term_crit, robot, track_override, presentation = args_tuple
    eid = ep["id"]
    seed = ep["seed"]
    t0 = time.perf_counter()
    agent = CodeOnlyPolicyAgent(mode="code-only")
    if endpoint is None:
        agent.perception.vision_skill.enabled = False
    else:
        agent.perception.vision_skill.async_mode = False
    agent.reset(seed=seed)
    fired_counts: Counter[str] = Counter()
    shield_hits = 0
    steps = 0
    reversals = 0
    yaw_flips = 0
    prev_thr_sign = 0
    prev_trn_sign = 0
    visit_cells: Counter[tuple[int, int]] = Counter()
    method = "city-native" if ep.get("backend") == "native" else "city-ue"
    with CityNavPhysicalAdapter(
        episode=eid,
        robot=robot,
        endpoint=endpoint,
        method=method,
        presentation=presentation,
        ticks=ticks,
        terminate_on_critical=term_crit,
        native_sensors=True if endpoint else False,
        eval_track=track_override,
    ) as env:
        obs, info = env.reset(seed=seed)
        length = float(info.get("referenceLengthM", ep.get("length", 50.0)))
        while True:
            act = agent.act(obs, blocking_vlm=False)
            if act.shield_triggered:
                shield_hits += 1
            thr_s = 1 if act.throttle > 0.05 else (-1 if act.throttle < -0.05 else 0)
            if thr_s != 0 and prev_thr_sign != 0 and thr_s != prev_thr_sign:
                reversals += 1
            if thr_s != 0:
                prev_thr_sign = thr_s
            trn_s = 1 if act.turn > 0.25 else (-1 if act.turn < -0.25 else 0)
            if trn_s != 0 and prev_trn_sign != 0 and trn_s != prev_trn_sign:
                yaw_flips += 1
            if trn_s != 0:
                prev_trn_sign = trn_s
            w_cur = getattr(agent, "_last_world", None)
            if w_cur is not None:
                visit_cells[(int(round(w_cur.ego.x / 0.5)), int(round(w_cur.ego.z / 0.5)))] += 1
            for s in getattr(agent, "_last_fired_skills", ()):
                fired_counts[s] += 1
            obs, _, term, trunc, info = env.step(act.throttle, act.turn, act.brake)
            steps += 1
            if term or trunc or info.get("status") != "running":
                break
        last_tele = agent.telemetry(include_arrows=False)
    revisit_pct = round(sum(v - 1 for v in visit_cells.values() if v > 8) / max(1, steps) * 100.0, 1)

    events = info.get("events", [])
    crit_events = [e for e in events if e.get("critical")]
    soft_events = [e for e in events if not e.get("critical")]
    first_crit = crit_events[0] if crit_events else None
    crit_tag = (
        f"{first_crit['code']}({first_crit.get('detail') or ''})"
        if first_crit
        else None
    )
    status = info.get("status", "failed")
    reason = info.get("reason") or info.get("trainingTermination") or status
    rem = float(info.get("referenceRemainingM", last_tele.get("goal", {}).get("remaining_m", length)))
    path_length = float(info.get("distanceTraveledM", length))
    progress = max(0.0, min(1.0, 1.0 - rem / max(1.0, length)))
    spl = length / max(length, path_length, 1e-6) if status == "success" and not crit_events else 0.0
    ego = last_tele.get("ego", {})
    road = last_tele.get("road", {})
    return {
        "id": eid,
        "sceneId": ep.get("sceneId", ""),
        "backend": ep.get("backend", ""),
        "family": ep.get("family", ""),
        "difficulty": ep.get("difficulty", ""),
        "evalTrack": obs.eval_track,
        "guidanceLevel": obs.guidance_level,
        "clutterLevel": ep.get("clutterLevel", "moderate"),
        "scenario": ep.get("scenario", ""),
        "look": ep.get("look", ""),
        "presentation": info.get("presentation"),
        "domain": ep.get("domain", ""),
        "crossings": [c.get("mode") for c in ep.get("crossings", [])],
        "length": round(length, 1),
        "remaining_m": round(rem, 2),
        "path_length_m": round(path_length, 2),
        "progress": round(progress, 3),
        "spl": round(spl, 4),
        "status": status,
        "reason": reason,
        "score": round(float(info.get("score", 0.0)), 1),
        "steps": steps,
        "sim_time": round(obs.sim_time, 2),
        "wall_s": round(time.perf_counter() - t0, 2),
        "first_crit": crit_tag,
        "crit_codes": [e["code"] for e in crit_events],
        "crit_details": [f"{e['code']}({e.get('detail') or ''})" for e in crit_events],
        "soft_codes": [e["code"] for e in soft_events],
        "social": info.get("social", {}),
        "shield_hits": shield_hits,
        "reversals": reversals,
        "yaw_flips": yaw_flips,
        "revisit_pct": revisit_pct,
        "top_skills": fired_counts.most_common(5),
        "last_ego": ego,
        "last_road": {
            "d": round(float(road.get("center_offset_m", 0.0)), 2),
            "front": round(float(road.get("front_clear_m", 9.0)), 2),
            "left": round(float(road.get("left_clear_m", 9.0)), 2),
            "right": round(float(road.get("right_clear_m", 9.0)), 2),
        },
        "last_mode": last_tele.get("policy", {}).get("mode_tag", ""),
    }


def summarize(rows: list[dict[str, Any]], label: str) -> dict[str, Any]:
    n = len(rows)
    succ = sum(1 for r in rows if r["status"] == "success")
    arrived_any = sum(1 for r in rows if r["reason"] in ("arrived", "unsafe"))
    no_crit = sum(1 for r in rows if not r["crit_codes"])
    # Separate RGB-only visual signal failures (red-light / guard-closed / stop-sign) when running headless
    rgb_sig_codes = {"red-light", "guard-closed", "stop-sign"}
    non_sig_fail = sum(
        1 for r in rows
        if r["status"] != "success" and not (r["crit_codes"] and all(c in rgb_sig_codes for c in r["crit_codes"]))
    )
    mean_score = sum(r["score"] for r in rows) / max(1, n)
    mean_prog = sum(r["progress"] for r in rows) / max(1, n)
    mean_ps = sum(float(r["social"].get("personalSpacePersonSeconds", 0.0)) for r in rows) / max(1, n)
    mean_nm = sum(float(r["social"].get("nearMisses", 0.0)) for r in rows) / max(1, n)
    mean_gc = sum(float(r["social"].get("groupIntrusions", 0.0)) for r in rows) / max(1, n)
    mean_rev = sum(float(r.get("reversals", 0)) for r in rows) / max(1, n)
    mean_yf = sum(float(r.get("yaw_flips", 0)) for r in rows) / max(1, n)
    mean_rvp = sum(float(r.get("revisit_pct", 0.0)) for r in rows) / max(1, n)

    fail_reasons = Counter()
    crit_details = Counter()
    soft_counts = Counter()
    by_track = defaultdict(lambda: [0, 0, 0.0])
    by_guidance = defaultdict(lambda: [0, 0, 0.0])  # [succ, total, score_sum]
    by_diff = defaultdict(lambda: [0, 0, 0.0])
    by_backend = defaultdict(lambda: [0, 0, 0.0])
    by_family = defaultdict(lambda: [0, 0, 0.0])
    by_scenario = defaultdict(lambda: [0, 0, 0.0])

    for r in rows:
        ok = 1 if r["status"] == "success" else 0
        for bucket, key in (
            (by_track, r.get("evalTrack", "track-c")),
            (by_guidance, r["guidanceLevel"]),
            (by_diff, r["difficulty"]),
            (by_backend, r["backend"]),
            (by_family, r["family"]),
            (by_scenario, r["scenario"]),
        ):
            bucket[key][0] += ok
            bucket[key][1] += 1
            bucket[key][2] += r["score"]
        if not ok:
            tag = r["first_crit"] or r["reason"]
            fail_reasons[tag] += 1
        for cd in r["crit_details"]:
            crit_details[cd] += 1
        for sc in r["soft_codes"]:
            soft_counts[sc] += 1

    print(f"\n==================== {label} (n={n}) ====================")
    print(
        f"Safe Success: {succ}/{n} ({100*succ/max(1,n):.1f}%) | "
        f"Arrived(any): {arrived_any}/{n} ({100*arrived_any/max(1,n):.1f}%) | "
        f"Zero-Crit: {no_crit}/{n} ({100*no_crit/max(1,n):.1f}%) | "
        f"Non-RGB-Sig Fails: {non_sig_fail}/{n}"
    )
    print(
        f"Mean Score: {mean_score:.1f} | Mean Progress: {100*mean_prog:.1f}% | "
        f"PS(p·s): {mean_ps:.2f} | NearMiss: {mean_nm:.2f} | GroupCut: {mean_gc:.2f}"
    )
    print(
        f"Anti-Oscillation: MeanReversals={mean_rev:.2f} | MeanYawFlips={mean_yf:.2f} | MeanRevisit%={mean_rvp:.1f}%"
    )
    print("Top Failure Modes:", fail_reasons.most_common(15))
    print("Top Soft Violations:", soft_counts.most_common(10))

    def _fmt(title: str, b: dict[str, list]):
        items = sorted(b.items(), key=lambda kv: kv[1][0] / max(1, kv[1][1]))
        parts = [f"{k}:{v[0]}/{v[1]}({100*v[0]/max(1,v[1]):.0f}%,sc={v[2]/max(1,v[1]):.0f})" for k, v in items]
        print(f"  {title:10s}: " + " | ".join(parts))

    _fmt("Track", by_track)
    _fmt("Backend", by_backend)
    _fmt("Guidance", by_guidance)
    _fmt("Difficulty", by_diff)
    _fmt("Family", by_family)
    _fmt("WorstScen", dict(sorted(by_scenario.items(), key=lambda kv: kv[1][0] / max(1, kv[1][1]))[:10]))

    return {
        "label": label,
        "n": n,
        "success": succ,
        "success_pct": round(100 * succ / max(1, n), 2),
        "arrived_any": arrived_any,
        "no_crit": no_crit,
        "non_sig_fail": non_sig_fail,
        "mean_score": round(mean_score, 2),
        "mean_progress_pct": round(100 * mean_prog, 2),
        "mean_ps": round(mean_ps, 3),
        "mean_near_miss": round(mean_nm, 3),
        "mean_group_cut": round(mean_gc, 3),
        "mean_reversals": round(mean_rev, 3),
        "mean_yaw_flips": round(mean_yf, 3),
        "mean_revisit_pct": round(mean_rvp, 2),
        "fail_reasons": dict(fail_reasons.most_common(25)),
        "soft_violations": dict(soft_counts.most_common(15)),
        "by_track": {k: {"succ": v[0], "n": v[1], "mean_score": round(v[2] / max(1, v[1]), 1)} for k, v in by_track.items()},
        "by_guidance": {k: {"succ": v[0], "n": v[1], "mean_score": round(v[2] / max(1, v[1]), 1)} for k, v in by_guidance.items()},
        "by_difficulty": {k: {"succ": v[0], "n": v[1], "mean_score": round(v[2] / max(1, v[1]), 1)} for k, v in by_diff.items()},
        "by_backend": {k: {"succ": v[0], "n": v[1], "mean_score": round(v[2] / max(1, v[1]), 1)} for k, v in by_backend.items()},
        "by_family": {k: {"succ": v[0], "n": v[1], "mean_score": round(v[2] / max(1, v[1]), 1)} for k, v in by_family.items()},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="validation")
    ap.add_argument("--workers", type=int, default=48)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="", help="Optional comma-separated explicit episode IDs")
    ap.add_argument("--backend", choices=("all", "native", "synthetic"), default="all")
    ap.add_argument("--endpoint", default=None)
    ap.add_argument("--presentation", choices=("cinematic", "standard"), help="Override the renderer's lighting")
    ap.add_argument("--ticks", type=int, default=2)
    ap.add_argument("--robot", default="go2")
    ap.add_argument("--track", choices=("auto", "track-a", "track-b", "track-c"), default="auto")
    ap.add_argument("--no-term-crit", action="store_true")
    ap.add_argument("--label", default="round")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    manifest = json.loads((ROOT / "benchmark" / "episodes.json").read_text(encoding="utf-8"))
    if args.ids.strip():
        wanted = [x.strip() for x in args.ids.split(",") if x.strip()]
        by_id = {e["id"]: e for e in manifest["episodes"]}
        eps = [by_id[eid] for eid in wanted if eid in by_id]
    else:
        eps = [e for e in manifest["episodes"] if e.get("split") == args.split]
        if args.backend != "all":
            eps = [e for e in eps if e.get("backend") == args.backend]
        if args.limit > 0:
            # Stratified sample if limit < len(eps)
            step = max(1, len(eps) // args.limit)
            eps = eps[::step][:args.limit]

    t0 = time.perf_counter()
    track_override = None if args.track == "auto" else args.track
    jobs = [(ep, args.endpoint, args.ticks, not args.no_term_crit, args.robot, track_override, args.presentation)
            for ep in eps]
    rows: list[dict[str, Any]] = []
    if args.endpoint or args.workers <= 1:
        for i, job in enumerate(jobs, 1):
            r = _eval_one(job)
            rows.append(r)
            print(f"  [{i:3d}/{len(jobs)}] {r['id']:20s} {r['guidanceLevel']:13s} {r['status']:7s} sc={r['score']:5.1f} prog={100*r['progress']:5.1f}% crit={r['first_crit']} ({r['wall_s']}s)", flush=True)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_eval_one, j) for j in jobs]
            for fut in as_completed(futs):
                rows.append(fut.result())

    rows.sort(key=lambda r: r["id"])
    summary = summarize(rows, f"{args.label} ({time.perf_counter() - t0:.1f}s)")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"summary": summary, "episodes": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved detailed results -> {out_path}")


if __name__ == "__main__":
    main()
