"""Run the three official ABotN splits with parallel, resumable CoaP evaluation."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import fcntl
import json
import multiprocessing as mp
import os
from itertools import groupby
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener


ROOT = Path(__file__).resolve().parents[1]
SPLIT_COUNTS = {"outdoor": 225, "indoor": 240, "poi": 163}
FINAL_STATUSES = {"stop", "max_steps", "collision"}


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def task_complete(result: Path, scene: str, task: str) -> bool:
    try:
        row = json.loads(result.read_bytes())
    except (FileNotFoundError, ValueError):
        return False
    return (isinstance(row, dict) and (row.get("episode_id"), row.get("task_id")) == (scene, task)
            and row.get("status") in FINAL_STATUSES and isinstance(row.get("metrics"), dict)
            and bool(row["metrics"]))


def show_progress(output, jobs):
    """Read official task paths without taking the run lock or moving partial results."""
    total = finished = 0
    for split, group in groupby(jobs, key=lambda job: job[0]):
        expected = done = complete_scenes = scenes = 0
        for _, scene, tasks in group:
            count = sum(task_complete(output / split / scene / task / "result.json", scene, task)
                        for task in tasks)
            expected += len(tasks)
            done += count
            scenes += 1
            complete_scenes += count == len(tasks)
        print(f"{split:7}  {done}/{expected} tasks  {complete_scenes}/{scenes} scenes")
        total += expected
        finished += done
    print(f"Total    {finished}/{total} tasks  {total - finished} pending")


def incomplete_tasks(output, job):
    split, scene, tasks = job
    pending = []
    for task in tasks:
        result = output / split / scene / task / "result.json"
        if result.is_file():
            if task_complete(result, scene, task):
                continue
            archived = output / "_logs" / "incomplete" / split / scene / task
            archived.mkdir(parents=True, exist_ok=True)
            result.replace(archived / f"{time.time_ns()}.json")
        pending.append(task)
    return pending


def run_worker(gpu, port, queue, output, smoke):
    os.environ.update(CUDA_VISIBLE_DEVICES=gpu, COAP_VISION_GPU="0")
    from abotn_bench.eval_runner import run_evaluation

    console = sys.stdout
    log_path = output / "_logs" / f"worker-{port}.log"
    with log_path.open("a", buffering=1) as log, redirect_stdout(log), redirect_stderr(log):
        while (job := queue.get()) is not None:
            split, scene, tasks = job
            for attempt in range(2):
                if not incomplete_tasks(output, job):
                    break
                try:
                    run_evaluation(
                        split=split, method="coap", device="cuda:0",
                        render_url=f"http://127.0.0.1:{port}/render_gs",
                        resume_dir=str(output / split), scenes_filter=[scene],
                        max_tasks=1 if smoke else None, skip_metrics=True,
                        report_dir=str(output / "_logs" / "scenes" / split / scene),
                    )
                except Exception as exc:
                    print(f"{split}/{scene} attempt {attempt + 1}: {exc!r}", flush=True)
            missing = incomplete_tasks(output, job)
            print(f"[GPU {gpu}] {split}/{scene} {len(tasks) - len(missing)}/{len(tasks)}", file=console, flush=True)


def evaluate(jobs, slots, port_base, output, smoke):
    renderers = []
    workers = []
    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    try:
        for i, (gpu, renderer_gpu) in enumerate(slots):
            port = port_base + i
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(("127.0.0.1", port))
            # The upstream renderer replaces CUDA_VISIBLE_DEVICES with --gpus.
            env = {**os.environ, "CUDA_VISIBLE_DEVICES": gpu, "ABOTN_RENDER_GPUS": renderer_gpu,
                   "ABOTN_RENDER_PORT": str(port), "ABOTN_MAX_SCENES_PER_GPU": "1"}
            with (output / "_logs" / f"render-{port}.log").open("a") as log:
                renderers.append(subprocess.Popen(
                    ["bash", str(ROOT / "scripts/run_abotn_render_server.sh")],
                    cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                ))

        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 120
        for i, renderer in enumerate(renderers):
            port = port_base + i
            while renderer.poll() is None and time.monotonic() < deadline:
                try:
                    with opener.open(f"http://127.0.0.1:{port}/ping", timeout=2):
                        break
                except OSError:
                    time.sleep(0.5)
            else:
                raise RuntimeError(f"Renderer {port} did not start. See {output}/_logs/render-{port}.log")

        for i, (gpu, _) in enumerate(slots):
            worker = ctx.Process(target=run_worker, args=(gpu, port_base + i, queue, output, smoke))
            worker.start()
            workers.append(worker)
        for job in jobs:
            queue.put(job)
        for _ in workers:
            queue.put(None)
        for worker in workers:
            worker.join()
        if any(worker.exitcode != 0 for worker in workers):
            raise RuntimeError(f"A benchmark worker exited early. See {output}/_logs and rerun the command to resume")
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
        for renderer in renderers:
            if renderer.poll() is None:
                os.killpg(renderer.pid, signal.SIGTERM)
        for worker in workers:
            worker.join()
        for renderer in renderers:
            renderer.wait()
        queue.cancel_join_thread()
        queue.close()


def summarize(output, jobs, elapsed):
    from nav_cap import COAP_NAME
    from abotn_bench.eval_runner import SPLIT_CONFIGS, analyze_poi, analyze_point, build_paper_comparison

    splits = {}
    progress = {}
    for split in dict.fromkeys(job[0] for job in jobs):
        expected = {(scene, task) for name, scene, tasks in jobs if name == split for task in tasks}
        folder = output / split
        actual = {(p.parent.parent.name, p.parent.name) for p in folder.glob("*/*/result.json")}
        if actual - expected:
            raise RuntimeError(f"{split} has {len(actual - expected)} unexpected results")
        progress[split] = {"completed": len(actual), "expected": len(expected)}
        if actual != expected:
            print(f"{split:7}  {len(actual)}/{len(expected)} tasks complete", flush=True)
            continue
        cfg = SPLIT_CONFIGS[split]
        if split == "poi":
            report = analyze_poi(result_dir=str(folder), mode=cfg["mode"],
                                 arrive_threshold=cfg["arrive_threshold"], per_scene=True, per_poi=False)
        else:
            report = analyze_point(result_dir=str(folder), mode=cfg["mode"], per_scene=True)
        comparison = build_paper_comparison(split, "coap", report)
        metrics = comparison["reproduced"]
        if metrics["count"] != len(expected):
            raise RuntimeError(f"Official scorer counted {metrics['count']} of {len(expected)} {split} tasks")
        write_json(folder / "paper_comparison.json", {
            "split": split, "method": "coap", "version": COAP_NAME, "comparison": comparison,
        })
        splits[split] = metrics

    complete = len(splits) == len(progress)
    write_json(output / "summary.json", {
        "version": COAP_NAME, "complete": complete, "wall_seconds_this_run": round(elapsed, 1),
        "progress": progress, "splits": splits,
    })
    for split, row in splits.items():
        print(f"{split:7}  n={row['count']:3}  SR {row['sr_all']:.2f}%  SPL {row['spl_all']:.2f}%")
    print(f"Summary: {output}/summary.json")
    return complete


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("all", *SPLIT_COUNTS), default="all")
    parser.add_argument("--gpus", help="Comma-separated indices within the visible CUDA devices (default: all)")
    parser.add_argument("--workers-per-gpu", type=int, default=2)
    parser.add_argument("--render-port-base", type=int, default=7040)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--smoke", action="store_true", help="Evaluate one official task per selected split")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print the task and GPU plan")
    mode.add_argument("--progress", action="store_true", help="Count completed official tasks without starting GPUs")
    args = parser.parse_args()
    if args.workers_per_gpu < 1:
        parser.error("--workers-per-gpu must be positive")

    os.environ.update(OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", HF_HUB_OFFLINE="1")
    from abotn_bench.config import RESULTS_ROOT, SPLIT_CONFIGS
    from nav_cap import COAP_VERSION
    from scripts.benchmark_sources import policy_fingerprint

    registry = ROOT / "nav_cap/skills/evolved/skill_registry.json"
    if json.loads(registry.read_text())["version"] != COAP_VERSION:
        parser.error(f"The installed CoaP policy requires skill registry v{COAP_VERSION}")
    default_output = (RESULTS_ROOT.parent / f"abotn_coap_v{COAP_VERSION}_smoke" if args.smoke
                      else RESULTS_ROOT / f"coap_v{COAP_VERSION}_full")
    output = (args.output or default_output).resolve()
    splits = tuple(SPLIT_COUNTS) if args.split == "all" else (args.split,)
    jobs = []
    for split in splits:
        annotations = sorted(Path(SPLIT_CONFIGS[split]["data_dir"]).glob("*/traj_*.json"))
        if len(annotations) != SPLIT_COUNTS[split]:
            parser.error(f"{split} dataset has {len(annotations)} tasks, expected {SPLIT_COUNTS[split]}")
        selected = annotations[:1] if args.smoke else annotations
        for scene, files in groupby(selected, key=lambda path: path.parent.name):
            jobs.append((split, scene, tuple(path.stem for path in files)))

    if args.progress:
        show_progress(output, jobs)
        return

    import torch
    visible = torch.cuda.device_count()
    selectors = os.environ.get("CUDA_VISIBLE_DEVICES", ",".join(map(str, range(visible)))).split(",")
    try:
        indices = list(map(int, args.gpus.split(","))) if args.gpus else list(range(visible))
    except ValueError:
        parser.error("--gpus must list CUDA device indices")
    if not indices or len(set(indices)) != len(indices) or any(i < 0 or i >= visible for i in indices):
        parser.error(f"Select distinct visible GPUs (found {visible})")
    selected_gpus = [selectors[i].strip() for i in indices]
    renderer_indices = {}
    if any(not gpu.isdecimal() for gpu in selected_gpus):
        unmasked_env = dict(os.environ)
        unmasked_env.pop("CUDA_VISIBLE_DEVICES", None)
        uuids = subprocess.check_output([
            sys.executable, "-c",
            "import torch; print(*(torch.cuda.get_device_properties(i).uuid "
            "for i in range(torch.cuda.device_count())), sep='\\n')",
        ], env=unmasked_env, text=True).splitlines()
        renderer_indices = {f"GPU-{uuid}": str(i) for i, uuid in enumerate(uuids)}
    devices = [(gpu, gpu if gpu.isdecimal() else renderer_indices[f"GPU-{torch.cuda.get_device_properties(i).uuid}"])
               for gpu, i in zip(selected_gpus, indices)]
    slots = (devices * args.workers_per_gpu)[:len(jobs)]
    if not 1 <= args.render_port_base <= 65536 - len(slots):
        parser.error("Render ports fall outside the TCP port range")
    print(f"CoaP v{COAP_VERSION}  {sum(len(job[2]) for job in jobs)} tasks  {len(jobs)} scene jobs  {len(slots)} workers  GPUs {indices}")
    if args.dry_run:
        for split in splits:
            print(f"{split}: {sum(len(tasks) for name, _, tasks in jobs if name == split)} tasks")
        return

    output.mkdir(parents=True, exist_ok=True)
    (output / "_logs").mkdir(exist_ok=True)
    timing_archive = RESULTS_ROOT.parent / "abotn_bench_archive" / "coap_v36"
    files = [*(ROOT / "nav_cap").rglob("*.py"), *(ROOT / "abotn_bench").rglob("*.py"),
             registry, ROOT / "configs/nav_cap_default.yaml"]
    start = time.monotonic()
    with (output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        metadata = output / "protocol.json"
        previous = json.loads(metadata.read_text()) if metadata.exists() else None
        signature = policy_fingerprint(ROOT, files, (previous or {}).get("source_sha256"))
        protocol = {"version": COAP_VERSION, "source_sha256": signature, "splits": SPLIT_CONFIGS, "smoke": args.smoke}
        if previous is not None:
            if previous != protocol:
                raise RuntimeError(f"Evaluation protocol differs from {metadata}. Use a new output directory")
        elif next(output.glob("*/*/*/result.json"), None) is not None:
            raise RuntimeError(f"Existing results in {output} have no protocol. Use a new output directory")
        else:
            write_json(metadata, protocol)

        pending = []
        pending_count = 0
        for job in jobs:
            split, scene, _ = job
            tasks = incomplete_tasks(output, job)
            if tasks:
                pending_count += len(tasks)
                steps = 0
                timing_dir = timing_archive / split
                if not timing_dir.is_dir():
                    timing_dir = RESULTS_ROOT / split / "coap"
                for task in tasks:
                    timing = timing_dir / scene / task / "result.json"
                    try:
                        steps += int(json.loads(timing.read_text())["steps"])
                    except (OSError, KeyError, TypeError, ValueError):
                        steps += 50
                weight = 1 if split == "indoor" else 2
                pending.append((weight * steps, job))
        print(f"Resuming {pending_count} pending tasks in {len(pending)} scenes", flush=True)
        try:
            if pending:
                pending.sort(reverse=True)
                evaluate([job for _, job in pending], slots[:len(pending)], args.render_port_base, output, args.smoke)
        finally:
            for job in jobs:
                incomplete_tasks(output, job)
            complete = summarize(output, jobs, time.monotonic() - start)
        if not complete:
            raise RuntimeError(f"Some tasks remain incomplete. See {output}/_logs and rerun to resume")


if __name__ == "__main__":
    main()
