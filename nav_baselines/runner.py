"""Run external baselines through CityNav's synchronous physical-sensor adapter."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from fractions import Fraction
import json
import os
from pathlib import Path
import time

import numpy as np

from nav_baselines.classic import ROOT, DynamicWindow, ModelPredictivePathIntegral, Orca, PurePursuit
from nav_baselines.pointgoal import POINT_GOAL_MODELS, PointGoalNavigation, checkpoint_path
from nav_baselines.xnavdp import EMBODIMENTS, NAVDP_CHECKPOINT, NAVDP_FPS, XNavDP
from nav_cap.adapters.citynav_adapter import DEFAULT_SENSOR_SUITE, CityNavPhysicalAdapter
from nav_cap.eval.metrics import EpisodeResult, aggregate_results
from nav_cap.harness.policy_engine import load_config
from nav_cap.harness.safety_shield import SafetyShield
from nav_cap.perception.pipeline import PerceptionPipeline


IMAGE_GOAL_METHODS = ("gnm", "vint", "nomad")
VLM_AGENT_METHODS = ("vlm-agent", "vlm-skill-agent", "llm-agent")
POINT_GOAL_RATES = {
    **{method: model.fps for method, model in POINT_GOAL_MODELS.items()},
    "x-navdp": NAVDP_FPS,
    "socialnav": 1,
    "navgpt3-vla": 1,
}
METHODS = ("pure-pursuit", "dwa", "orca", "mppi", "vlm-waypoints", *VLM_AGENT_METHODS, *IMAGE_GOAL_METHODS, *POINT_GOAL_RATES)


def build_policy(args, sources, obs, seed):
    if args.policy == "pure-pursuit":
        return PurePursuit()
    if args.policy == "dwa":
        return DynamicWindow(sources, obs.step_dt)
    if args.policy == "orca":
        return Orca()
    if args.policy == "mppi":
        return ModelPredictivePathIntegral(sources, obs.step_dt, seed)
    if args.policy == "vlm-waypoints":
        from nav_baselines.vlm import VlmWaypoints

        return VlmWaypoints(args.vlm_url, args.vlm_model)
    if args.policy in VLM_AGENT_METHODS:
        from nav_baselines.vlm_agent import VlmAgentPolicy

        return VlmAgentPolicy(
            args.vlm_url,
            args.vlm_model,
            mode=args.policy,
            interval=getattr(args, "vlm_interval", 0.8),
        )
    if args.policy in POINT_GOAL_MODELS:
        return PointGoalNavigation(args.policy, args.runtime, args.device, obs.step_dt)
    if args.policy == "x-navdp":
        return XNavDP(args.runtime, args.device, seed, args.robot, obs)
    if args.policy == "socialnav":
        from nav_baselines.socialnav import SocialNavigation

        return SocialNavigation(args.runtime, args.device, seed)
    if args.policy == "navgpt3-vla":
        from nav_baselines.navgpt3 import NavGPTNavigation, route_instruction

        return NavGPTNavigation(
            args.runtime, args.device, seed,
            args.instruction or route_instruction(obs.route, macro_waypoints=obs.macro_waypoints, eval_track=obs.eval_track),
        )

    from nav_baselines.visual import VisualNavigation

    return VisualNavigation(args.policy, args.runtime, args.goal_image, args.device, seed)


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    temp.replace(path)


@contextmanager
def record_rgb(path, rgb, ticks):
    import av

    if rgb is None:
        raise RuntimeError("RGB recording requires a rendered observation")
    partial = path.with_suffix(".part.mp4")
    with av.open(str(partial), "w", options={"movflags": "+faststart"}) as video:
        stream = video.add_stream("libx264", rate=Fraction(20, ticks), options={"preset": "ultrafast", "crf": "22"})
        stream.width, stream.height = rgb.shape[1], rgb.shape[0]
        stream.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 1

        def append(frame):
            for packet in stream.encode(av.VideoFrame.from_ndarray(frame, format="rgb24")):
                video.mux(packet)

        try:
            yield append
        finally:
            for packet in stream.encode():
                video.mux(packet)
    partial.replace(path)


RGB_ONLY_POLICIES = {
    "pure-pursuit", "flowpilot", "citywalker", "mbra", "s2e-bc",
    "socialnav", "navgpt3-vla", "gnm", "vint", "nomad",
}


def _policy_sample_period(policy_name: str, vlm_interval: float = 0.8) -> float:
    if policy_name in POINT_GOAL_RATES:
        return 1.0 / POINT_GOAL_RATES[policy_name]
    if policy_name in IMAGE_GOAL_METHODS:
        return 0.25
    if policy_name in ("vlm-agent", "vlm-skill-agent", "vlm-waypoints"):
        return max(0.2, float(vlm_interval))
    return 0.0


def run_episode(args, episode, seed, directory, *, preloaded_policy=None, policy_holder=None):
    directory.mkdir(parents=True, exist_ok=False)
    params = load_config()
    params["open_vocab_vision"] = {"enabled": False}
    params["rare_vlm"] = {"enabled": False}
    perception = PerceptionPipeline(params)
    shield = SafetyShield(params["shield"]) if args.shield else None
    if getattr(args, "exact_pose", False):
        sensors = [dict(s) for s in DEFAULT_SENSOR_SUITE]
    else:
        # Ordinary delayed/noisy GPS/IMU profile for fair non-RTK evaluation
        sensors = [dict(s) if s["type"] not in {"imu", "gps"} else {"id": s["id"], "type": s["type"]}
                   for s in DEFAULT_SENSOR_SUITE]
    need_native_sensors = bool(args.shield or (args.policy not in RGB_ONLY_POLICIES))
    clock_mode = getattr(args, "clock_mode", "step-locked")
    sample_period = _policy_sample_period(args.policy, getattr(args, "vlm_interval", 0.8))
    deadlock_s = float(getattr(args, "deadlock_s", 45.0))
    deadlock_reason = ""
    anchor_xy: tuple[float, float] | None = None
    anchor_t = 0.0
    times_ms = []
    delay_ticks_total = 0
    path_length = 0.0
    prev_xy = None
    last_action = None
    reversals = 0
    yaw_flips = 0
    prev_thr_sign = 0
    prev_trn_sign = 0
    visit_cells: Counter[tuple[int, int]] = Counter()
    last_rem_m = 0.0
    start = time.perf_counter()
    track_override = getattr(args, "track", "auto")
    if track_override == "auto":
        track_override = None
    with ExitStack() as stack:
        env = stack.enter_context(CityNavPhysicalAdapter(
            episode=episode, robot=args.robot, endpoint=args.endpoint, ticks=args.ticks,
            sensors=sensors, native_sensors=need_native_sensors, eval_track=track_override,
        ))
        obs, info = env.reset(seed=seed)
        cached = policy_holder.get("policy") if isinstance(policy_holder, dict) else preloaded_policy
        if cached is not None:
            policy = cached
            if hasattr(policy, "reset_episode"):
                reset_kw = {"seed": seed}
                if args.policy == "navgpt3-vla":
                    from nav_baselines.navgpt3 import route_instruction
                    reset_kw["instruction"] = args.instruction or route_instruction(
                        obs.route, macro_waypoints=obs.macro_waypoints, eval_track=obs.eval_track
                    )
                if args.policy in IMAGE_GOAL_METHODS:
                    reset_kw["goal_images"] = args.goal_image
                policy.reset_episode(**reset_kw)
            elif hasattr(policy, "reset"):
                policy.reset()
        else:
            policy = build_policy(args, args.runtime / "src", obs, seed)
            if isinstance(policy_holder, dict):
                policy_holder["policy"] = policy
            elif hasattr(policy, "close"):
                stack.callback(policy.close)
        trace = stack.enter_context((directory / "trace.jsonl").open("w", encoding="utf-8"))
        if env.last_rgb_jpeg:
            (directory / "start.jpg").write_bytes(env.last_rgb_jpeg)
        append_frame = None
        if args.record_video:
            append_frame = stack.enter_context(record_rgb(directory / "rgb.mp4", obs.rgb, args.ticks))
            append_frame(obs.rgb)
        length = float(np.linalg.norm(np.diff(obs.route, axis=0), axis=1).sum())
        done = False
        for step in range(args.max_steps):
            if not getattr(args, "exact_pose", False) and obs.gps_exact:
                raise RuntimeError("Expected ordinary GPS profile")
            t0 = time.perf_counter()
            world = perception.process(obs, last_action=last_action)
            action = policy.act(world, obs)
            if shield is not None:
                action = shield.filter(action, world)
            compute_s = time.perf_counter() - t0
            times_ms.append(compute_s * 1000)
            # In real-time clock mode, advance world with previous action during policy inference latency!
            step_delay_ticks = 0
            if clock_mode == "realtime" and compute_s > obs.step_dt:
                step_delay_ticks = min(60, max(1, int(round((compute_s - obs.step_dt) / 0.05))))
                delay_ticks_total += step_delay_ticks
                prev_thr = last_action.throttle if last_action is not None else 0.0
                prev_trn = last_action.turn if last_action is not None else 0.0
                prev_brk = last_action.brake if last_action is not None else True
                obs, _, term, trunc, info = env.step(prev_thr, prev_trn, prev_brk, render=False, ticks=step_delay_ticks)
                done = term or trunc
                if done:
                    break
            xy = (world.ego.x, world.ego.z)
            if prev_xy is not None:
                path_length += float(np.hypot(xy[0] - prev_xy[0], xy[1] - prev_xy[1]))
            prev_xy = xy
            if anchor_xy is None or float(np.hypot(xy[0] - anchor_xy[0], xy[1] - anchor_xy[1])) >= 0.50:
                anchor_xy = xy
                anchor_t = obs.sim_time
            elif deadlock_s > 0.0 and (obs.sim_time - anchor_t) >= deadlock_s:
                deadlock_reason = "deadlock-timeout"
                done = True
                break
            last_rem_m = float(world.goal.remaining_route_m)
            visit_cells[(int(round(xy[0] / 0.5)), int(round(xy[1] / 0.5)))] += 1
            thr_s = 1 if action.throttle > 0.05 else (-1 if action.throttle < -0.05 else 0)
            if thr_s != 0 and prev_thr_sign != 0 and thr_s != prev_thr_sign:
                reversals += 1
            if thr_s != 0:
                prev_thr_sign = thr_s
            trn_s = 1 if action.turn > 0.25 else (-1 if action.turn < -0.25 else 0)
            if trn_s != 0 and prev_trn_sign != 0 and trn_s != prev_trn_sign:
                yaw_flips += 1
            if trn_s != 0:
                prev_trn_sign = trn_s
            row = {"step": step, "time_s": obs.sim_time, "position_est_xz": xy, "yaw": world.ego.yaw,
                   "remaining_m": world.goal.remaining_route_m, "action": asdict(action),
                   "compute_ms": round(compute_s * 1000, 2), "delay_ticks": step_delay_ticks}
            prediction = getattr(policy, "last_prediction", None)
            if prediction is not None:
                row["point_goal_prediction"] = prediction
            trace.write(json.dumps(row, allow_nan=False) + "\n")
            next_sim_t = obs.sim_time + obs.step_dt
            need_render = True
            allow_skip_render = (not need_native_sensors) or (
                args.policy in ("x-navdp", "vlm-agent", "vlm-skill-agent", "vlm-waypoints")
            )
            if not args.record_video and sample_period > obs.step_dt + 1e-6 and allow_skip_render:
                last_samp = getattr(policy, "last_sample", None)
                next_samp = getattr(policy, "next_sample", None)
                if next_samp is not None:
                    need_render = (next_sim_t + 1e-5) >= next_samp
                elif last_samp is not None:
                    need_render = (next_sim_t - last_samp) >= (sample_period - 1e-5)
            obs, _, term, trunc, info = env.step(action.throttle, action.turn, action.brake, render=need_render)
            if append_frame is not None:
                append_frame(obs.rgb)
            last_action = action
            done = term or trunc
            if done:
                break
        if env.last_rgb_jpeg:
            (directory / "end.jpg").write_bytes(env.last_rgb_jpeg)
        decisions = getattr(policy, "decisions", [])
        if decisions:
            write_json(directory / "decisions.json", decisions)

    events = info["events"]
    social = info.get("social", {})
    critical = sum(bool(event["critical"]) for event in events)
    success = info["status"] == "success" and critical == 0 and not deadlock_reason
    reason = deadlock_reason or info.get("reason") or info.get("trainingTermination") or "step-limit"
    status_out = "failed" if deadlock_reason else info["status"]
    result = EpisodeResult(
        episode_id=episode, robot_id=args.robot, mode=args.policy, status=status_out, reason=reason,
        success=success, score=float(info["score"]), sim_time_s=info["simTick"] * 0.05, steps=len(times_ms),
        spl=round(length / max(length, path_length, 1e-6), 4) if success else 0.0,
        critical_violations=critical, violation_counts=dict(Counter(event["code"] for event in events)),
        personal_space_ps=social.get("personalSpacePersonSeconds", 0.0), group_intrusions=social.get("groupIntrusions", 0),
        near_misses=social.get("nearMisses", 0), pedestrian_contacts=social.get("pedestrianContacts", 0),
        min_clearance_m=social.get("minimumSurfaceClearance"), min_ttc_s=social.get("minimumTtc"),
        mean_abs_accel=social.get("meanAbsoluteAcceleration", 0.0), mean_abs_jerk=social.get("meanAbsoluteJerk", 0.0),
        mean_step_ms=round(float(np.mean(times_ms)), 2), p95_step_ms=round(float(np.percentile(times_ms, 95)), 2),
        vlm_calls=len(decisions), vlm_call_rate_pct=100 * len(decisions) / len(times_ms),
    )
    revisit_pct = round(sum(v - 1 for v in visit_cells.values() if v > 8) / max(1, len(times_ms)) * 100.0, 2)
    progress = round(max(0.0, min(1.0, 1.0 - last_rem_m / max(1.0, length))), 4)
    payload = {
        "result": result.to_dict(), "seed": seed, "shield": args.shield,
        "eval_track": obs.eval_track, "guidance_level": obs.guidance_level,
        "corridor_width_m": obs.corridor_width_m,
        "route_length_m": round(length, 2), "remaining_m": round(last_rem_m, 2),
        "progress": progress, "path_length_m": round(path_length, 2),
        "reversals": reversals, "yaw_flips": yaw_flips, "revisit_pct": revisit_pct,
        "clock_mode": clock_mode, "delay_ticks_total": delay_ticks_total,
        "sensor_profile": (
            "exact RTK GPS/IMU, simulator LiDAR or synchronous CARLA sensors"
            if getattr(args, "exact_pose", False)
            else "ordinary GPS/IMU, simulator LiDAR or synchronous CARLA sensors"
        ),
        "render_method": env.method if args.endpoint else None, "wall_s": round(time.perf_counter() - start, 2),
        "completed": done, "events": events, "checkpoint_progress": info.get("checkpointProgress"),
        "goal_images": [str(p) for p in args.goal_image],
    }
    if args.policy in POINT_GOAL_RATES or args.policy in VLM_AGENT_METHODS:
        payload["point_goal_model" if args.policy in POINT_GOAL_RATES else "vlm_agent"] = policy.metadata
    if args.record_video:
        payload["rgb_video"] = "rgb.mp4"
    write_json(directory / "result.json", payload)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=METHODS, required=True)
    parser.add_argument("--episodes", default="native-02-e02", help="Comma-separated Episode IDs")
    parser.add_argument("--robot", choices=("go2", "b2", "g1"), default="go2")
    parser.add_argument("--endpoint", help="CityNav render service URL, omitted for simulated LiDAR only")
    parser.add_argument("--ticks", type=int, default=2)
    parser.add_argument("--seed", type=int, help="Override the manifest seed")
    parser.add_argument("--max-steps", type=int, default=8000)
    parser.add_argument("--shield", action="store_true", help="Apply the shared CoaP safety filter to all actions")
    parser.add_argument("--track", choices=("auto", "track-a", "track-b", "track-c"), default="auto",
                        help="Fair Evaluation Protocol track override (auto=episode default, track-a=Macro Point-Goal, track-b=BEV Map+Inst, track-c=Precise Social)")
    parser.add_argument("--clock-mode", choices=("step-locked", "realtime"), default="step-locked",
                        help="step-locked waits for policy inference; realtime advances world during inference latency")
    parser.add_argument("--exact-pose", action="store_true", help="Use exact RTK GPS/IMU parity with CoaP")
    parser.add_argument("--record-video", action="store_true", help="Save synchronized RGB as an MP4 per episode")
    eden_root = Path(os.environ.get("CITYNAV_EDEN_ROOT", ROOT / ".eden"))
    parser.add_argument("--runtime", type=Path, default=eden_root / "baselines")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--vlm-url", default="http://127.0.0.1:8878/v1")
    parser.add_argument("--vlm-model", default="auto")
    parser.add_argument("--vlm-interval", type=float, default=0.8, help="Query cadence (seconds) for vlm-agent/vlm-skill-agent/llm-agent")
    parser.add_argument("--goal-image", type=Path, action="append", default=[], help="Ordered ImageGoal references")
    parser.add_argument("--instruction", help="English route instruction for navgpt3-vla")
    parser.add_argument("--device", default="cpu", help="Inference device for learned goal-conditioned policies")
    args = parser.parse_args()
    if args.max_steps < 1 or not 1 <= args.ticks <= 20:
        parser.error("--max-steps must be positive and --ticks must be 1–20")
    if args.record_video and not args.endpoint:
        parser.error("--record-video requires a render --endpoint")
    if args.policy in (*IMAGE_GOAL_METHODS, "vlm-waypoints", "vlm-agent", "vlm-skill-agent", *POINT_GOAL_RATES) and not args.endpoint:
        parser.error("This policy requires a render --endpoint")
    if args.policy in IMAGE_GOAL_METHODS and not args.goal_image:
        parser.error("An ImageGoal policy requires at least one --goal-image")
    if args.policy in IMAGE_GOAL_METHODS:
        checkpoint = args.runtime / "checkpoints" / f"{args.policy}.pth"
        if not checkpoint.is_file():
            parser.error(f"Missing ImageGoal checkpoint {checkpoint}")
    if args.policy in POINT_GOAL_MODELS:
        checkpoint = checkpoint_path(args.runtime, args.policy)
        if not checkpoint.is_file():
            parser.error(f"Missing PointGoal checkpoint {checkpoint}. Run scripts/install_recent_nav_baselines.sh.")
    if args.policy == "x-navdp":
        if args.robot not in EMBODIMENTS:
            parser.error("X-NavDP provides Go2 and G1 embodiments for CityNav")
        checkpoint = args.runtime / "checkpoints" / NAVDP_CHECKPOINT
        source = args.runtime / "src/NavDP/baselines/x-navdp/eval/src/policy_agent.py"
        if not checkpoint.is_file() or not source.is_file():
            parser.error("Install X-NavDP with scripts/install_recent_nav_baselines.sh --x-navdp.")
    if args.policy in {"socialnav", "navgpt3-vla"}:
        folder = "socialnav" if args.policy == "socialnav" else "navgpt3"
        checkpoint = args.runtime / "checkpoints" / folder
        index = checkpoint / "model.safetensors.index.json"
        shards = set(json.loads(index.read_text())["weight_map"].values()) if index.is_file() else set()
        if not shards or any(not (checkpoint / shard).is_file() for shard in shards):
            parser.error(f"Incomplete model bundle at {checkpoint}. Run scripts/install_recommended_nav_baselines.sh {folder}.")
        if not args.device.startswith("cuda"):
            parser.error(f"{args.policy} needs a CUDA --device")
    if args.policy in POINT_GOAL_RATES:
        rate = POINT_GOAL_RATES[args.policy]
        if 20 % (args.ticks * rate):
            parser.error(f"{args.policy} needs RGB at {rate} Hz. Use --ticks 1.")
    for path in args.goal_image:
        if not path.is_file():
            parser.error(f"Missing goal image {path}")
    names = [name.strip() for name in args.episodes.split(",")]
    if len(set(names)) != len(names) or any(not name for name in names):
        parser.error("Use distinct, nonempty episode IDs")
    if args.goal_image and len(names) != 1:
        parser.error("Use one episode per ImageGoal reference set")
    manifest = json.loads((ROOT / "benchmark/episodes.json").read_text())
    catalog = {e["id"]: e for key in ("episodes", "challenges", "socialEpisodes") for e in manifest[key]}
    unknown = set(names) - catalog.keys()
    if unknown:
        parser.error(f"Unknown benchmark episodes {sorted(unknown)}")
    args.output.mkdir(parents=True, exist_ok=False)
    results = []
    for name in names:
        seed = args.seed if args.seed is not None else catalog[name]["seed"]
        result = run_episode(args, name, seed, args.output / name)
        results.append(result)
        print(f"{name} {result.reason} score={result.score} steps={result.steps}", flush=True)
    write_json(args.output / "results.json", {"summary": aggregate_results(results), "episodes": [r.to_dict() for r in results]})


if __name__ == "__main__":
    main()
