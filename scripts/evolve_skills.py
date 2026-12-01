#!/usr/bin/env python3
"""Offline vLLM-driven Skill Library Evolution CLI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nav_cap.evolution.evolution_loop import SkillEvolutionEngine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(ROOT / "configs" / "evolution_config.yaml"))
    parser.add_argument("--iterations", type=int, default=4)
    parser.add_argument("--train-episodes", default=None, help="Optional comma-separated train episode IDs")
    parser.add_argument("--val-episodes", default=None, help="Optional comma-separated val episode IDs")
    parser.add_argument("--endpoint", default=None, help="Optional UE5 rendered endpoint URL")
    parser.add_argument("--vlm-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--vlm-model", default="coap-architect")
    parser.add_argument("--ticks", type=int, default=2)
    parser.add_argument("--registry", default=None)
    parser.add_argument("--out-dir", default=str(ROOT / ".eden" / "results" / "nav_cap" / "evolution"))
    args = parser.parse_args()

    engine = SkillEvolutionEngine(
        config_path=args.config,
        registry_path=args.registry,
        endpoint=args.endpoint,
        vllm_base_url=args.vlm_url,
        vllm_model=args.vlm_model,
        out_dir=args.out_dir,
    )
    if not engine.architect.health_check():
        print(f"[Evolution] ERROR: vLLM endpoint unreachable at {args.vlm_url}", file=sys.stderr)
        sys.exit(2)

    train_eps = [e.strip() for e in args.train_episodes.split(",")] if args.train_episodes else None
    val_eps = [e.strip() for e in args.val_episodes.split(",")] if args.val_episodes else None
    report = engine.run(
        iterations=args.iterations,
        train_episodes=train_eps,
        val_episodes=val_eps,
        ticks=args.ticks,
    )
    print(json.dumps({"final_version": report["final_version"], "best_val_objective": report["best_val_objective"]}, indent=2))


if __name__ == "__main__":
    main()
