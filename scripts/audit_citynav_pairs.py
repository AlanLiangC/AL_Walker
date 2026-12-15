"""Verify rendered CoCo records, then score matched validation episodes or a test snapshot."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import subprocess
import sys
from collections import Counter, deque
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nav_cap.eval.benchmark_metrics import (
    _record_from_runner_result, compute_method_metrics, load_manifest_catalog, load_records_from_path,
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


@cache
def lidar_warmup():
    # Same sensor timing as CityEngine. Native packets use the current
    # RGB-D tick. On synthetic streets some initial scans are not due yet.
    code = """
    import fs from 'node:fs';
    import {createDomain} from './src/domain.mjs';
    import {captureTick, sensorTiming} from './src/measurements.mjs';
    const episodes = JSON.parse(fs.readFileSync('benchmark/episodes.json')).episodes;
    const warmup = {};
    for (const ep of episodes) {
        const cfg = sensorTiming({type:'lidar'}, createDomain(ep.domain ?? 'ideal', ep.seed));
        let count = 0;
        if (ep.backend !== 'native') {
            while (captureTick(2 * count, .05, cfg) < 0) count++;
        }
        warmup[ep.id] = count;
    }
    console.log(JSON.stringify(warmup));
    """
    return json.loads(subprocess.check_output(["node", "--input-type=module", "-e", code], cwd=ROOT))


def load_protocol(folder, split):
    protocol = json.loads((folder / "_protocol.json").read_text())
    manifest = sha256((ROOT / "benchmark/episodes.json").read_bytes()).hexdigest()
    expected = dict(split=split, method="coap", ticks=2, max_steps=6000, track="auto", robot="go2",
                    clock_mode="step-locked", presentation="cinematic", deadlock_seconds=0,
                    record_trace=True, exact_pose=True, shield=False, manifest_sha256=manifest)
    for key, value in expected.items():
        require(protocol.get(key) == value, f"{folder}: unexpected {key}")
    return protocol


def audit_episode(path, protocol, catalog):
    eid = path.name
    meta = catalog[eid]
    d = json.loads((path / "result.json").read_text())
    raw, frames = d["result"], d["sensor_frames"]
    steps = raw["steps"]
    require((path / ".done").is_file() and meta["split"] == protocol["split"], f"{eid}: split/done")
    require(raw["episode_id"] == eid and raw["mode"] == "coap" and raw["robot_id"] == "go2"
            and d["seed"] == d["planner_seed"] == meta["seed"] and d["eval_track"] == meta["evalTrack"]
            and d["registry_version"] == protocol["coap_version"] and d["clock_mode"] == "step-locked"
            and raw["presentation"] == "cinematic", f"{eid}: run metadata")
    renderer = {"native": "city-native", "synthetic": "city-ue"}[meta["backend"]]
    require(d["render_method"] == renderer and frames["rgb"] == frames["depth"] == steps
            and 0 < steps <= protocol["max_steps"], f"{eid}: rendering or sensor count")
    require(steps - frames["lidar"] == min(steps, lidar_warmup()[eid]), f"{eid}: LiDAR count")
    cap = raw["reason"] == "step-limit"
    require((cap and steps == protocol["max_steps"]) or (not cap and d["completed"]), f"{eid}: incomplete")
    critical = [e for e in d["events"] if e.get("critical")]
    require(len(critical) == raw["critical_violations"] and
            raw["success"] == (raw["status"] == "success" and not critical), f"{eid}: success")
    record = _record_from_runner_result(d, "coap", catalog)
    require(record.safe_success == raw["success"] and (not cap or record.is_timeout), f"{eid}: score")

    modes = Counter()
    # End-of-run diagnostics only. A red/yellow prediction is not evidence
    # that a real lamp was present, or that the policy could legally move.
    stationary_signal_steps = 0
    # The protocol fixes two 50 ms ticks per observation. Keep just the
    # final minute and use actual positions, including while traffic holds
    # pause the policy's stuck timer.
    tail = deque(maxlen=600)
    with gzip.open(path / "trace.jsonl.gz") as stream:
        for step in range(1, steps + 1):
            sample = json.loads(stream.readline())
            require(sample["step"] == step, f"{eid}: trace skipped step {step}")
            modes[sample["policy"]["mode"]] += 1
            ego = sample["ego"]
            signal_hold = sample["traffic"]["state"] in {"RED", "YELLOW"} and abs(ego["speed_mps"]) < .05
            if step > steps - tail.maxlen:
                close = any(a["type"] in {"PED", "BIKE"} and a["surface_m"] < .45 for a in sample["agents"])
                tail.append((ego["x"], ego["z"], signal_hold, close))
            if signal_hold:
                stationary_signal_steps += 1
            else:
                stationary_signal_steps = 0
        last = json.loads(stream.readline())
        require(last["terminal"] and last["steps"] == steps and not stream.read(1)
                and last["reason"] == record.reason and last["status"] == record.status
                and last["sim_tick"] in (2 * steps, 2 * steps - 1), f"{eid}: terminal")

    end_x, end_z, _, _ = tail[-1]
    tail_radius = max(math.hypot(x - end_x, z - end_z) for x, z, _, _ in tail)
    return record, dict(
        success=int(record.safe_success), reason=record.reason,
        event=critical[0]["code"] if critical else "", detail=critical[0].get("detail") if critical else "",
        steps=steps, progress=record.progress,
        collision=int(record.has_collision), ped_collision=int(record.has_coll_ped),
        ps=record.personal_space_ps, near_misses=record.near_misses, groups=record.group_intrusions,
        revisit_pct=record.revisit_pct, end_stuck_s=round(d["last_ego"]["stuck_s"], 2),
        water_brakes=d["shield_frames"].get("HARD_WATER_EDGE_STOP", 0),
        ttc_brakes=d["shield_frames"].get("HARD_TTC_STOP", 0),
        gap_rejoin=modes["GAP_REJOIN"], flank_yield_turn=modes["FLANK_YIELD_TURN"],
        flank_separate=modes["FLANK_SEPARATE"],
        predictive_pass=modes["PREDICTIVE_PASS"], bottleneck_yield=modes["BOTTLENECK_YIELD"],
        group_outer_edge=modes["GROUP_OUTER_EDGE"],
        confined_timeout=int(record.is_timeout and len(tail) == tail.maxlen and tail_radius < .5),
        tail_radius_m=round(tail_radius, 4), tail_signal_steps=sum(s for _, _, s, _ in tail),
        tail_close_steps=sum(c for _, _, _, c in tail),
        near_contact_hold=d["shield_frames"].get("NEAR_CONTACT_HOLD", 0),
        end_signal_wait_s=round(stationary_signal_steps * .1, 1),
        lidar_warmup=steps - frames["lidar"],
    )


def summarize(items):
    # Match the benchmark's sorted result.json ordering even at rounding ties.
    items = sorted(items, key=lambda item: item[0].episode_id)
    rows = [row for _, row in items]
    confined = [row for row in rows if row["confined_timeout"]]
    close = [row for row in confined if row["tail_close_steps"] > 300]
    return dict(metrics=compute_method_metrics([r for r, _ in items]),
                outcomes=Counter(row["event"] or row["reason"] for row in rows),
                final_minute=dict(confined_timeouts=len(confined),
                                  signal_50s=sum(row["tail_signal_steps"] >= 500 for row in confined),
                                  close_30s=len(close),
                                  close_episode_ps=round(sum(row["ps"] for row in close), 2),
                                  all_episode_ps=round(sum(row["ps"] for row in rows), 2)),
                stuck_over_30s=sum(r.is_timeout and row["end_stuck_s"] > 30 for r, row in items),
                signal_wait_50s=sum(r.is_timeout and row["end_signal_wait_s"] >= 50 for r, row in items),
                water_over_100=sum(row["water_brakes"] > 100 for row in rows),
                totals={k: sum(row[k] for row in rows) for k in
                        ("success", "steps", "collision", "ped_collision", "water_brakes", "ttc_brakes",
                         "gap_rejoin", "flank_yield_turn", "flank_separate", "near_contact_hold", "lidar_warmup",
                         "predictive_pass", "bottleneck_yield", "group_outer_edge")})


def snapshot(folder, cutoff, catalog):
    # Never include partially written episodes in an estimate or a denominator.
    protocol = load_protocol(folder, "test")
    ids = sorted(f.parent.name for f in folder.glob("*/.done") if f.stat().st_mtime <= cutoff.timestamp())
    require(ids, "No completed test episodes at this cutoff")
    summary = {"cutoff_utc": cutoff.astimezone(timezone.utc).isoformat(), "protocol": protocol}
    records = [audit_episode(folder / eid, protocol, catalog) for eid in ids]
    summary["overall"] = summarize(records)
    for backend in ("native", "synthetic"):
        group = [p for p in records if p[0].backend == backend]
        if group:
            all_times = [m["maxSeconds"] for m in catalog.values()
                         if m["split"] == "test" and m["backend"] == backend]
            summary[backend] = dict(summarize(group), full_n=len(all_times),
                                    full_mean_limit_s=round(mean(all_times), 2),
                                    seen_mean_limit_s=round(mean(catalog[r.episode_id]["maxSeconds"]
                                                                 for r, _ in group), 2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def transfer_selection(record, catalog):
    """Rebuild the outdoor panel from its pre-run exclusion list, independent of scores."""
    excluded = set(record["excluded"])
    require(len(excluded) == len(record["excluded"]) and
            all(catalog[e]["split"] == "validation" for e in excluded), "Invalid exclusion list")
    require(record["order"] == "ascending SHA256(coco-generalization:<id>)", "Unexpected sampling rule")
    candidates = [ep for ep in json.loads((ROOT / "benchmark/episodes.json").read_text())["episodes"]
                  if ep["split"] == "validation" and ep["domain"] == "outdoor" and ep["id"] not in excluded]
    selected = []
    for family in sorted({ep["family"] for ep in candidates}):
        ids = (ep["id"] for ep in candidates if ep["family"] == family)
        ranked = sorted(ids, key=lambda eid: sha256(("coco-generalization:" + eid).encode()).digest())
        selected.extend(ranked[:2 if family == "native" else 1])
    require(record["episodes"] == selected and len(selected) == 16, "Outdoor panel differs from preselection")
    return {"transfer": selected}


def compare(folder, catalog):
    selection = json.loads((folder / "selection.json").read_text())
    # Keep historical calibration episodes separate from a fresh held-out
    # panel. Each audit produces its own denominator and score report.
    layouts = ({"development": 36, "check": 14}, {"paired": 50}, {"held_out": 12},
               {"regression": 10}, {"regression": 15})
    sizes = {key: len(items) for key, items in selection.items()}
    if "excluded" in selection:
        selection = transfer_selection(selection, catalog)
    else:
        require(sizes in layouts, f"Unexpected validation selection {sizes}")
    ids = [eid for items in selection.values() for eid in items]
    subset_by_id = {eid: key for key, items in selection.items() for eid in items}
    require(len(ids) == len(subset_by_id) and all(catalog[e]["split"] == "validation" for e in ids),
            "Duplicate or non-validation episode")
    stages = ("before", "after")
    protocols = {stage: load_protocol(folder / stage, "validation") for stage in stages}
    a, b = protocols.values()
    require({k for k in a.keys() | b.keys() if a.get(k) != b.get(k)} ==
            {"coap_version", "coap_source_sha256"}, "Expected only a policy change")
    groups = {"all": ids}
    if len(selection) > 1:
        groups.update(selection)
    for field in ("backend", "evalTrack"):
        for key in sorted({catalog[eid][field] for eid in ids}):
            groups[key] = [eid for eid in ids if catalog[eid][field] == key]
    rows = {eid: dict(id=eid, subset=subset_by_id[eid],
                      track=catalog[eid]["evalTrack"], backend=catalog[eid]["backend"],
                      family=catalog[eid]["family"], seed=catalog[eid]["seed"]) for eid in ids}
    result = dict(protocols=protocols)
    for stage in stages:
        source = folder / stage
        for marker in (".done", "result.json", "trace.jsonl.gz"):
            require({f.parent.name for f in source.glob("*/" + marker)} == set(ids), f"{stage}: {marker}")
        pairs = {eid: audit_episode(source / eid, protocols[stage], catalog) for eid in ids}
        for eid, (_, row) in pairs.items():
            rows[eid].update({f"{stage}_{k}": v for k, v in row.items()})
        result[stage] = {name: summarize([pairs[i] for i in subset]) for name, subset in groups.items()}
        official = load_records_from_path(source, catalog=catalog)
        require(set(official) == {"coap"} and result[stage]["all"]["metrics"] ==
                compute_method_metrics(official["coap"]), f"{stage}: benchmark score mismatch")
    result["paired_success"] = {
        name: [eid for eid in ids if (rows[eid]["before_success"], rows[eid]["after_success"]) == pattern]
        for name, pattern in (("gained", (0, 1)), ("lost", (1, 0)), ("retained", (1, 1)))}
    with (folder / "pairs.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[ids[0]]))
        writer.writeheader()
        writer.writerows(rows.values())
    (folder / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({s: result[s]["all"] for s in stages} | {"paired_success": result["paired_success"]},
                     indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Pair directory, or a running test's coap directory")
    parser.add_argument("--snapshot", type=datetime.fromisoformat, help="Read test records as of ISO UTC time")
    args = parser.parse_args()
    if args.snapshot:
        require(args.snapshot.tzinfo is not None, "Specify timezone in --snapshot")
        snapshot(args.folder, args.snapshot, load_manifest_catalog())
    else:
        compare(args.folder, load_manifest_catalog())
