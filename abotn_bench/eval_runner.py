"""Closed-loop batch evaluator for ABotN-PointBench (Outdoor/Indoor) and ABotN-POIBench.

Uses upstream `abotn_evaluator` (`PointGoalEvaluator`, `PoiGoalEvaluator`,
`point_goal.metrics.analyze_and_report`, `poi_goal.metrics.analyze_and_report`)
verbatim so that all collision checks, difficulty splits, and metric formulas
match the ABot-N1 paper bit-for-bit.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import time
from typing import Any, Optional

import numpy as np
import requests

from abotn_bench.agents import create_agent
from abotn_bench.config import (
    DEFAULT_RENDER_URL,
    PAPER_BENCHMARK_RESULTS,
    RESULTS_ROOT,
    SPLIT_CONFIGS,
    ensure_abotn_on_path,
)
from nav_cap import COAP_NAME

ensure_abotn_on_path()
from abotn_evaluator.poi_goal.evaluator import PoiGoalEvalConfig, PoiGoalEvaluator  # noqa: E402
from abotn_evaluator.poi_goal.metrics import analyze_and_report as analyze_poi  # noqa: E402
from abotn_evaluator.point_goal.evaluator import PointGoalEvaluator, make_eval_config  # noqa: E402
from abotn_evaluator.point_goal.metrics import analyze_and_report as analyze_point  # noqa: E402
from abotn_evaluator.render_client import CameraConfig, GaussianRenderer  # noqa: E402
from abotn_evaluator.scene import Episode, GaussianScene  # noqa: E402


class LocalGaussianRenderer(GaussianRenderer):
    """GaussianRenderer with persistent HTTP keep-alive session (bypassing proxies) and per-request render_scale."""

    def __init__(self, render_url: str, render_scale: float = 1.0, **kwargs: Any) -> None:
        super().__init__(render_url=render_url, **kwargs)
        self.render_scale = float(render_scale)
        self._session = requests.Session()
        self._session.trust_env = False

    def _render_request(self, cam_extrinsics: str, scene_id: str, need_depth: bool = False):
        import base64
        import io
        from PIL import Image

        payload = {
            "cam_extrinsics": cam_extrinsics,
            "cam_intrinsics": self.camera_config.intrinsics_colmap,
            "scene_id": scene_id,
            "return_depth_img": need_depth,
            "return_depth_npz": need_depth,
            "render_scale": self.render_scale,
        }
        last_error = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._session.post(self.render_url, json=payload, timeout=self.timeout)
                if resp.status_code == 200:
                    if need_depth:
                        data = resp.json()
                        rgb = Image.open(io.BytesIO(base64.b64decode(data["image"])))
                        d_img = Image.open(io.BytesIO(base64.b64decode(data["depth_img"]))) if "depth_img" in data else None
                        d_arr = np.load(io.BytesIO(base64.b64decode(data["depth_npz"])))["depth"] if "depth_npz" in data else None
                        return rgb, d_img, d_arr
                    return Image.open(io.BytesIO(resp.content))
                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except Exception as exc:
                last_error = str(exc)
            if attempt < self.max_retries:
                time.sleep(self.retry_backoff * (2 ** attempt))
        print(f"[LocalGaussianRenderer] Render failed for {scene_id}: {last_error}")
        return None


class ContextPointGoalEvaluator(PointGoalEvaluator):
    """Exact upstream PointGoalEvaluator + `set_task_context` hook before each task."""

    def __init__(self, *args: Any, split_id: str = "outdoor", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.split_id = split_id

    def _evaluate_task(self, agent, episode, task, short_memory, episode_dir):
        if hasattr(agent, "set_task_context"):
            agent.set_task_context(episode=episode, task=task, renderer=self.renderer, split=self.split_id)
        return super()._evaluate_task(agent, episode, task, short_memory, episode_dir)


class ContextPoiGoalEvaluator(PoiGoalEvaluator):
    """Exact upstream PoiGoalEvaluator + `set_task_context` hook before each task."""

    def __init__(self, *args: Any, split_id: str = "poi", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.split_id = split_id

    def _evaluate_task(self, agent, episode, task, short_memory, episode_dir):
        if hasattr(agent, "set_task_context"):
            agent.set_task_context(episode=episode, task=task, renderer=self.renderer, split=self.split_id)
        return super()._evaluate_task(agent, episode, task, short_memory, episode_dir)


class SelectedGaussianScene(GaussianScene):
    """Load annotations and collision maps only for the assigned scenes."""

    def __init__(self, data_dir: str, map_dir: str, scene_ids: list[str]) -> None:
        self.scene_ids = set(scene_ids)
        super().__init__(local_data_path=data_dir, local_map_path=map_dir)

    def _load_all_episodes(self) -> None:
        for directory in sorted(Path(self.local_data_path).iterdir()):
            if directory.name not in self.scene_ids or not directory.is_dir():
                continue
            episode = Episode.from_scene_dir(str(directory))
            if self.local_map_path:
                map_path = Path(self.local_map_path) / episode.episode_id
                if map_path.exists():
                    episode._load_map_data(str(map_path))
            self.episodes.append(episode)


def filter_scene(
    scene: GaussianScene,
    scenes_filter: Optional[list[str]] = None,
    max_tasks: Optional[int] = None,
    shard_index: int = 0,
    num_shards: int = 1,
) -> GaussianScene:
    """Optionally subset scenes/tasks (or shard across multiple workers) in deterministic order."""
    episodes = list(scene.episodes)
    if scenes_filter:
        allow = set(scenes_filter)
        episodes = [ep for ep in episodes if ep.episode_id in allow]

    if num_shards > 1:
        # Scene-coherent sharding to maximize 3DGS GPU cache hits
        episodes = [ep for idx, ep in enumerate(episodes) if idx % num_shards == shard_index]

    if max_tasks is not None and max_tasks > 0:
        kept = []
        remaining = max_tasks
        for ep in episodes:
            if remaining <= 0:
                break
            if len(ep.tasks) <= remaining:
                kept.append(ep)
                remaining -= len(ep.tasks)
            else:
                ep.tasks = ep.tasks[:remaining]
                kept.append(ep)
                remaining = 0
        episodes = kept

    scene.episodes = episodes
    return scene


def build_paper_comparison(split: str, method: str, report: dict[str, Any]) -> dict[str, Any]:
    """Compare reproduced official metrics side-by-side with ABot-N1 paper tables."""
    paper_rows = PAPER_BENCHMARK_RESULTS.get(split, [])
    paper_match = next((r for r in paper_rows if r.get("id") == method), None)
    overall = report.get("overall", {}) or {}
    groups = report.get("groups", {}) or {}

    if split == "poi":
        repro = {
            "count": overall.get("count", 0),
            "sr_all": round(float(overall.get("success_rate", 0.0)) * 100.0, 2),
            "spl_all": round(float(overall.get("spl", 0.0)) * 100.0, 2),
        }
    elif split == "outdoor":
        repro = {
            "count": overall.get("count", 0),
            "sr_all": round(float(overall.get("sr_new", 0.0)) * 100.0, 2),
            "sr_l": round(float(groups.get("short", {}).get("sr_new", 0.0)) * 100.0, 2),
            "sr_m": round(float(groups.get("medium", {}).get("sr_new", 0.0)) * 100.0, 2),
            "sr_h": round(float(groups.get("long", {}).get("sr_new", 0.0)) * 100.0, 2),
            "spl_all": round(float(overall.get("spl_new", 0.0)) * 100.0, 2),
            "spl_l": round(float(groups.get("short", {}).get("spl_new", 0.0)) * 100.0, 2),
            "spl_m": round(float(groups.get("medium", {}).get("spl_new", 0.0)) * 100.0, 2),
            "spl_h": round(float(groups.get("long", {}).get("spl_new", 0.0)) * 100.0, 2),
            "raw_sr": round(float(overall.get("success_rate", 0.0)) * 100.0, 2),
            "tcr_new": round(float(overall.get("tcr_new", 0.0)) * 100.0, 2),
            "dcr_new": round(float(overall.get("dcr_new", 0.0)) * 100.0, 2),
        }
    else:  # indoor
        repro = {
            "count": overall.get("count", 0),
            "sr_all": round(float(overall.get("sr_new", 0.0)) * 100.0, 2),
            "sr_l": round(float(groups.get("easy", {}).get("sr_new", 0.0)) * 100.0, 2),
            "sr_h": round(float(groups.get("hard", {}).get("sr_new", 0.0)) * 100.0, 2),
            "spl_all": round(float(overall.get("spl_new", 0.0)) * 100.0, 2),
            "spl_l": round(float(groups.get("easy", {}).get("spl_new", 0.0)) * 100.0, 2),
            "spl_h": round(float(groups.get("hard", {}).get("spl_new", 0.0)) * 100.0, 2),
            "raw_sr": round(float(overall.get("success_rate", 0.0)) * 100.0, 2),
            "tcr_new": round(float(overall.get("tcr_new", 0.0)) * 100.0, 2),
            "dcr_new": round(float(overall.get("dcr_new", 0.0)) * 100.0, 2),
        }

    delta = {}
    if paper_match:
        for k in ("sr_all", "spl_all", "sr_l", "sr_m", "sr_h"):
            if k in paper_match and k in repro:
                delta[k] = round(repro[k] - float(paper_match[k]), 2)

    return {
        "split": split,
        "method": method,
        "reproduced": repro,
        "paper": paper_match,
        "delta": delta,
    }


def run_evaluation(
    *,
    split: str,
    method: str,
    render_url: str = DEFAULT_RENDER_URL,
    device: str = "cuda:2",
    output_dir: Optional[str] = None,
    resume_dir: Optional[str] = None,
    report_dir: Optional[str] = None,
    max_steps: int = 100,
    save_render_images: bool = False,
    scenes_filter: Optional[list[str]] = None,
    max_tasks: Optional[int] = None,
    shard_index: int = 0,
    num_shards: int = 1,
    skip_metrics: bool = False,
    agent_kwargs: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if split not in SPLIT_CONFIGS:
        raise ValueError(f"Unknown split {split!r}, expected one of {list(SPLIT_CONFIGS)}")
    scfg = SPLIT_CONFIGS[split]

    if resume_dir:
        run_dir = Path(resume_dir).resolve()
    elif output_dir:
        run_dir = Path(output_dir).resolve()
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir = (RESULTS_ROOT / split / f"{method}_{ts}").resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    reports = Path(report_dir).resolve() if report_dir else run_dir
    reports.mkdir(parents=True, exist_ok=True)

    # Check render server health before loading heavy model weights
    ping_url = render_url.rsplit("/", 1)[0] + "/ping"
    sess = requests.Session()
    sess.trust_env = False
    r = sess.get(ping_url, timeout=5)
    if r.status_code != 200:
        raise RuntimeError(f"3DGS render server not ready at {ping_url}: HTTP {r.status_code}")

    if scenes_filter:
        scene = SelectedGaussianScene(scfg["data_dir"], scfg["map_dir"], scenes_filter)
    else:
        scene = GaussianScene(local_data_path=scfg["data_dir"], local_map_path=scfg["map_dir"])
    filter_scene(scene, max_tasks=max_tasks, shard_index=shard_index, num_shards=num_shards)
    print(f"[ABotN-Eval] split={split} method={method} episodes={len(scene.episodes)} tasks={scene.total_tasks} out={run_dir}")

    renderer = LocalGaussianRenderer(
        render_url=render_url,
        camera_config=CameraConfig(),
        num_views=3,
        render_scale=float(scfg["render_scale"]),
    )

    akw = dict(agent_kwargs or {})
    akw.setdefault("device", device)
    akw.setdefault("arrive_threshold", float(scfg["arrive_threshold"]))
    if method == "coap":
        akw.setdefault("mode", scfg["mode"])
    if method == "socialnav":
        akw.setdefault("step_scale", 0.30 if scfg["mode"] == "indoor" else 0.60)
    if method in ("gnm", "vint", "nomad") and split == "poi":
        akw.setdefault("single_goal_image", True)

    t0 = time.time()
    agent = create_agent(method, **akw)
    try:
        if scfg["task_type"] == "poi_goal":
            eval_cfg = PoiGoalEvalConfig(
                render_url=render_url,
                max_steps=int(max_steps),
                arrive_threshold=float(scfg["arrive_threshold"]),
                collision_mode=str(scfg.get("collision_mode", "hard")),
                occ_dilation_meters=float(scfg["occ_dilation_meters"]),
                save_render_images=bool(save_render_images),
            )
            evaluator = ContextPoiGoalEvaluator(
                scene=scene, renderer=renderer, config=eval_cfg, output_dir=str(run_dir), split_id=split
            )
            evaluator.evaluate(
                agent, result_path=str(reports / "eval_summary.json"),
                resume_dir=str(run_dir) if resume_dir else None,
            )
            report = {} if skip_metrics else analyze_poi(
                result_dir=str(run_dir),
                mode=scfg["mode"],
                arrive_threshold=float(scfg["arrive_threshold"]),
                per_scene=True,
                per_poi=False,
            )
        else:
            eval_cfg = make_eval_config(
                mode=scfg["mode"],
                render_url=render_url,
                max_steps=int(max_steps),
                save_render_images=bool(save_render_images),
            )
            evaluator = ContextPointGoalEvaluator(
                scene=scene, renderer=renderer, config=eval_cfg, output_dir=str(run_dir), split_id=split
            )
            evaluator.evaluate(agent, resume_dir=str(run_dir) if resume_dir else None)
            report = {} if skip_metrics else analyze_point(
                result_dir=str(run_dir),
                mode=scfg["mode"],
                per_scene=True,
            )
    finally:
        if hasattr(agent, "close"):
            agent.close()

    wall_s = round(time.time() - t0, 2)
    comparison = build_paper_comparison(split, method, report) if report else {}
    meta = {
        "split": split,
        "method": method,
        "device": device,
        "render_url": render_url,
        "max_steps": max_steps,
        "wall_seconds": wall_s,
        "comparison": comparison,
        "agent_kwargs": akw,
    }
    if method == "coap":
        meta["version"] = COAP_NAME
    (reports / "paper_comparison.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    if comparison:
        repro = comparison["reproduced"]
        paper = comparison.get("paper")
        print(f"\n[ABotN-Eval Summary] split={split} method={method} wall={wall_s}s")
        print(f"  Reproduced: {repro}")
        if paper:
            print(f"  Paper Ref : SR={paper.get('sr_all')}%, SPL={paper.get('spl_all')}%  |  Delta={comparison.get('delta')}")
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="Run official-protocol ABotN-Bench evaluation.")
    parser.add_argument("--split", required=True, choices=["outdoor", "indoor", "poi"])
    parser.add_argument("--method", required=True)
    parser.add_argument("--render-url", default=DEFAULT_RENDER_URL)
    parser.add_argument("--device", default="cuda:2")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--resume-dir", default=None)
    parser.add_argument("--max-steps", type=int, default=100)
    parser.add_argument("--save-render-images", action="store_true")
    parser.add_argument("--scenes", nargs="*", default=None)
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--num-shards", type=int, default=1)
    parser.add_argument("--skip-metrics", action="store_true")
    parser.add_argument("--agent-kwarg", action="append", default=[], help="Extra key=val passed to agent")
    args = parser.parse_args()

    akw: dict[str, Any] = {}
    for kv in args.agent_kwarg:
        if "=" not in kv:
            continue
        k, v = kv.split("=", 1)
        if v.lower() in ("true", "false"):
            akw[k] = v.lower() == "true"
        else:
            try:
                akw[k] = int(v)
            except ValueError:
                try:
                    akw[k] = float(v)
                except ValueError:
                    akw[k] = v

    run_evaluation(
        split=args.split,
        method=args.method,
        render_url=args.render_url,
        device=args.device,
        output_dir=args.output_dir,
        resume_dir=args.resume_dir,
        max_steps=args.max_steps,
        save_render_images=args.save_render_images,
        scenes_filter=args.scenes,
        max_tasks=args.max_tasks,
        shard_index=args.shard_index,
        num_shards=args.num_shards,
        skip_metrics=args.skip_metrics,
        agent_kwargs=akw,
    )


if __name__ == "__main__":
    main()
