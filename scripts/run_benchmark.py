#!/usr/bin/env python3
"""Run AL_Walker CoaP benchmark (Code-Only or Code+Rare-VLM) with pure physical sensors."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nav_cap.eval.benchmark_runner import load_manifest_episodes, run_episodes_batch


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", help="Comma-separated episode IDs (overrides --split/--category)")
    parser.add_argument("--split", default="val", choices=["train", "val", "test", "all"])
    parser.add_argument("--category", default="social", choices=["standard", "social", "challenge", "all"])
    parser.add_argument("--prefix", default="")
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--robot", default="go2", choices=["go2", "b2", "g1"])
    parser.add_argument("--mode", default="code-only", choices=["code-only", "code+rare-vlm"])
    parser.add_argument("--endpoint", default=None, help="Rendered UE5 service URL, e.g. http://127.0.0.1:8771")
    parser.add_argument("--method", default=None, help="city-native or city-ue")
    parser.add_argument("--presentation", choices=("cinematic", "standard"), help="Override the renderer's lighting")
    parser.add_argument("--vlm-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--vlm-model", default="coap-architect")
    parser.add_argument("--ticks", type=int, default=2)
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--registry", default=None)
    parser.add_argument("--output", type=Path, default=ROOT / ".eden" / "results" / "nav_cap" / "bench")
    args = parser.parse_args()

    if args.episodes:
        eps = [e.strip() for e in args.episodes.split(",") if e.strip()]
    else:
        eps = load_manifest_episodes(
            ROOT, split=args.split, category=args.category, limit=args.limit, prefix=args.prefix
        )

    print(f"[Benchmark] Running {len(eps)} episodes | mode={args.mode} | endpoint={args.endpoint or 'none'}", flush=True)
    results, summary = run_episodes_batch(
        eps,
        robot_id=args.robot,
        mode=args.mode,
        endpoint=args.endpoint,
        method=args.method,
        presentation=args.presentation,
        seed=args.seed,
        ticks=args.ticks,
        registry_path=args.registry,
        vlm_base_url=args.vlm_url,
        vlm_model=args.vlm_model,
        workers=args.workers,
    )

    args.output.mkdir(parents=True, exist_ok=True)
    payload = {
        "summary": summary,
        "episodes": [r.to_dict() for r in results],
    }
    out_file = args.output / "results.json"
    out_file.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    print(f"[Benchmark] Saved -> {out_file}", flush=True)


if __name__ == "__main__":
    main()
