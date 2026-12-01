"""End-to-end offline Skill-Library Evolution Loop with Validation Pareto Promotion."""
from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any

import yaml

from nav_cap.eval.benchmark_runner import load_manifest_episodes, run_episodes_batch
from nav_cap.eval.metrics import compute_composite_score
from nav_cap.evolution.failure_forensics import build_failure_report
from nav_cap.evolution.llm_architect import LlmPolicyArchitect
from nav_cap.skills.registry import DEFAULT_REGISTRY_PATH, SkillRegistry


class SkillEvolutionEngine:
    """Iteratively evolves pure-Python Code-Only skills using CityNav train/val episodes + local vLLM."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        *,
        registry_path: Path | str | None = None,
        project_root: Path | None = None,
        endpoint: str | None = None,
        vllm_base_url: str | None = None,
        vllm_model: str | None = None,
        out_dir: Path | str | None = None,
    ) -> None:
        self.project_root = project_root or Path(__file__).resolve().parents[2]
        cfg_file = Path(config_path) if config_path else self.project_root / "configs" / "evolution_config.yaml"
        self.cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) if cfg_file.exists() else {}

        vllm_cfg = self.cfg.get("vllm", {})
        evo_cfg = self.cfg.get("evolution", {})
        self.endpoint = endpoint if endpoint is not None else evo_cfg.get("rendered_endpoint")
        self.method = evo_cfg.get("method")
        self.workers = int(evo_cfg.get("workers", 6))
        self.weights = dict(evo_cfg.get("objective_weights", {}))
        self.min_val_gain = float(evo_cfg.get("min_val_gain", 0.25))
        self.seed_base = int(evo_cfg.get("seed_base", 1729))

        self.registry = SkillRegistry(registry_path=registry_path or DEFAULT_REGISTRY_PATH)
        self.architect = LlmPolicyArchitect(
            base_url=vllm_base_url or str(vllm_cfg.get("base_url", "http://127.0.0.1:8000/v1")),
            model=vllm_model or str(vllm_cfg.get("model", "coap-architect")),
            temperature=float(vllm_cfg.get("temperature", 0.25)),
            max_tokens=int(vllm_cfg.get("max_tokens", 2400)),
            timeout_s=float(vllm_cfg.get("timeout_s", 90.0)),
            sandbox=self.registry.sandbox,
        )
        self.out_dir = Path(out_dir) if out_dir else self.project_root / ".eden" / "results" / "nav_cap" / "evolution"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def _select_curriculum(self, train_count: int, val_count: int) -> tuple[list[str], list[str]]:
        # Mix training social episodes (high behavioral richness) + standard episodes
        train_social = load_manifest_episodes(self.project_root, split="train", category="social", limit=max(4, int(train_count * 0.7)))
        train_std = load_manifest_episodes(self.project_root, split="train", category="standard", limit=max(2, train_count - len(train_social)))
        train_eps = list(dict.fromkeys(train_social + train_std))[:train_count]

        val_social = load_manifest_episodes(self.project_root, split="val", category="social", limit=max(4, int(val_count * 0.7)))
        val_std = load_manifest_episodes(self.project_root, split="val", category="standard", limit=max(2, val_count - len(val_social)))
        val_eps = list(dict.fromkeys(val_social + val_std))[:val_count]
        return train_eps, val_eps

    def run(
        self,
        *,
        iterations: int | None = None,
        train_episodes: list[str] | None = None,
        val_episodes: list[str] | None = None,
        ticks: int = 2,
    ) -> dict[str, Any]:
        evo_cfg = self.cfg.get("evolution", {})
        n_iters = int(iterations if iterations is not None else evo_cfg.get("iterations", 4))
        t_cnt = int(evo_cfg.get("train_episodes_per_iter", 10))
        v_cnt = int(evo_cfg.get("val_anchor_episodes", 8))

        if train_episodes is None or val_episodes is None:
            auto_train, auto_val = self._select_curriculum(t_cnt, v_cnt)
            train_episodes = train_episodes or auto_train
            val_episodes = val_episodes or auto_val

        print(f"[Evolution] Train batch ({len(train_episodes)}): {train_episodes[:5]}...", flush=True)
        print(f"[Evolution] Val anchor ({len(val_episodes)}): {val_episodes[:5]}...", flush=True)
        print(f"[Evolution] Rendered endpoint: {self.endpoint or 'headless-fast'}", flush=True)

        # Baseline evaluation on Val anchor set
        val_res, val_sum = run_episodes_batch(
            val_episodes,
            mode="code-only",
            endpoint=self.endpoint,
            method=self.method,
            seed=self.seed_base,
            ticks=ticks,
            registry_path=str(self.registry.registry_path),
            workers=self.workers,
        )
        best_val_obj = compute_composite_score(val_sum, self.weights)
        best_solved = {r.episode_id for r in val_res if r.success}
        print(
            f"[Evolution] Baseline v{self.registry.version} Val: SR={val_sum['success_rate']:.2%}, "
            f"Score={val_sum['mean_score']:.1f}, PS={val_sum['mean_personal_space_ps']:.2f}, "
            f"Grp={val_sum['mean_group_intrusions']:.2f}, Obj={best_val_obj:.2f}",
            flush=True,
        )

        history_log: list[dict[str, Any]] = [
            {"iteration": 0, "version": self.registry.version, "val_summary": val_sum, "val_objective": best_val_obj}
        ]
        past_rejections: list[str] = []

        for it in range(1, n_iters + 1):
            t0 = time.perf_counter()
            print(f"\n[Evolution] === Iteration {it}/{n_iters} ===", flush=True)
            train_res, train_sum = run_episodes_batch(
                train_episodes,
                mode="code-only",
                endpoint=self.endpoint,
                method=self.method,
                seed=self.seed_base + it,
                ticks=ticks,
                registry_path=str(self.registry.registry_path),
                workers=self.workers,
            )
            dossier = build_failure_report(train_res, train_sum, max_cases=4)
            print(
                f"[Evolution] Train SR={train_sum['success_rate']:.2%}, "
                f"Failures={dossier['failure_clusters']}",
                flush=True,
            )

            backup_records = self.registry.snapshot_records()
            backup_version = self.registry.version

            try:
                candidate, diagnosis = self.architect.propose_skill_patch(
                    dossier,
                    backup_records,
                    past_rejections=past_rejections,
                    max_repair_attempts=int(evo_cfg.get("max_repair_attempts", 3)),
                )
            except Exception as exc:
                print(f"[Evolution] Architect failed on iter {it}: {exc}", flush=True)
                history_log.append({"iteration": it, "accepted": False, "error": str(exc)})
                continue

            print(
                f"[Evolution] Candidate `{candidate.name}` v{candidate.version} (prio={candidate.priority}): {diagnosis}",
                flush=True,
            )

            # Temporarily register candidate & evaluate on Validation Anchor Set
            self.registry.register(candidate, save=True)
            cand_val_res, cand_val_sum = run_episodes_batch(
                val_episodes,
                mode="code-only",
                endpoint=self.endpoint,
                method=self.method,
                seed=self.seed_base,
                ticks=ticks,
                registry_path=str(self.registry.registry_path),
                workers=self.workers,
            )
            cand_obj = compute_composite_score(cand_val_sum, self.weights)
            cand_solved = {r.episode_id for r in cand_val_res if r.success}
            regressions = sorted(best_solved - cand_solved)
            gain = cand_obj - best_val_obj

            max_reg = int(evo_cfg.get("max_regression_count", 0))
            accepted = (gain >= self.min_val_gain) and (len(regressions) <= max_reg)

            entry = {
                "iteration": it,
                "candidate_skill": candidate.name,
                "candidate_version": candidate.version,
                "diagnosis": diagnosis,
                "train_summary": train_sum,
                "val_summary": cand_val_sum,
                "val_objective": round(cand_obj, 3),
                "gain": round(gain, 3),
                "regressions": regressions,
                "accepted": accepted,
                "elapsed_s": round(time.perf_counter() - t0, 1),
            }
            history_log.append(entry)

            if accepted:
                self.registry.version = backup_version + 1
                self.registry.evolution_history.append(
                    {
                        "version": self.registry.version,
                        "skill": candidate.name,
                        "diagnosis": diagnosis[:180],
                        "val_sr": cand_val_sum["success_rate"],
                        "val_score": cand_val_sum["mean_score"],
                        "val_objective": round(cand_obj, 3),
                    }
                )
                self.registry.save()
                best_val_obj = cand_obj
                best_solved = cand_solved
                print(
                    f"[Evolution] PROMOTED -> Registry v{self.registry.version}! "
                    f"Val SR={cand_val_sum['success_rate']:.2%}, Obj={cand_obj:.2f} (+{gain:.2f})",
                    flush=True,
                )
            else:
                # Rollback cleanly
                self.registry.restore_records(backup_records, backup_version, save=True)
                note = (
                    f"Iter {it}: modifying `{candidate.name}` ({diagnosis[:90]}) "
                    f"changed Val Obj by {gain:+.2f} with regressions={regressions}."
                )
                past_rejections.append(note)
                print(
                    f"[Evolution] REJECTED & ROLLED BACK (gain={gain:+.2f}, regressions={regressions}).",
                    flush=True,
                )

            (self.out_dir / "evolution_log.json").write_text(
                json.dumps(history_log, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )

        report = {
            "final_version": self.registry.version,
            "best_val_objective": round(best_val_obj, 3),
            "iterations": history_log,
        }
        (self.out_dir / "evolution_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return report
