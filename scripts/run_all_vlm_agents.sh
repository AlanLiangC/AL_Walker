#!/usr/bin/env bash
# ==============================================================================
# CityNav v5 — Sweep ALL Locally Testable Multimodal VLMs for Agent-as-Policy
# ==============================================================================
# Runs `vlm-agent` and `vlm-skill-agent` sequentially across every local
# multimodal VLM weight verified compatible with vLLM 0.19.1 + 8x48GB GPUs,
# reusing run_full_benchmark.sh (automatic GPU topology, scene-coherent sharding,
# atomic .done resume, clean teardown between models) and incrementally building
# one unified cross-model Markdown + LaTeX leaderboard.
#
# Examples:
#   # Dry-run topology check across all 14 verified VLMs
#   bash scripts/run_all_vlm_agents.sh --gpus 8 --split test --dry-run
#
#   # Full test sweep across all 14 VLMs (500 test eps x 2 methods per VLM)
#   bash scripts/run_all_vlm_agents.sh --gpus 8 --split test --output .eden/results/full_test_all_vlms
#
#   # Curated 8-model core sweep (best cost/coverage across scales & families)
#   bash scripts/run_all_vlm_agents.sh --gpus 8 --tier core --split test --output .eden/results/full_test_core_vlms
#
#   # Custom subset
#   bash scripts/run_all_vlm_agents.sh --gpus 8 --models "qwen2.5-vl-7b,qwen3.6-35b-fp8,gemma-3-27b,qwen2.5-vl-72b" --split test
# ==============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

GPUS=8
GPU_IDS=""
METHODS="vlm-agent,vlm-skill-agent"
SPLIT="test"
TIER="all"          # all (14 VLMs) | core (8 representative VLMs)
MODELS_OVERRIDE=""
OUT_DIR=""
TRACK=""
CLOCK_MODE="step-locked"
ROBOT="go2"
MAX_STEPS=3000
VLM_INTERVAL="0.8"
IDS=""
DRY_RUN=0
STOP_ON_ERROR=0

usage() {
  cat <<EOF
Usage: bash scripts/run_all_vlm_agents.sh [options]

Options:
  --gpus N                 Number of GPUs (default: 8)
  --gpu-ids 0,1,...        Explicit GPU indices
  --method LIST            Agent methods (default: vlm-agent,vlm-skill-agent)
  --split NAME             Dataset split: test | validation | train (default: test)
  --tier all|core          Model sweep tier (default: all = 14 verified VLMs; core = 8 key VLMs)
  --models M1,M2,...       Explicit comma-separated list of model aliases/paths (overrides --tier)
  --output DIR             Root output directory (default: .eden/results/all_vlms_<split>_<ts>)
  --track TRACK            Override eval track (auto|track-a|track-b|track-c)
  --clock-mode MODE        step-locked (default) | realtime
  --robot NAME             go2 (default) | b2 | g1
  --max-steps N            Max steps per episode (default: 1800)
  --vlm-interval SEC       VLM query interval seconds (default: 0.8)
  --ids EP1,EP2,...        Optional explicit episode IDs (for mini verification)
  --stop-on-error          Abort sweep immediately if any model fails (default: log & continue)
  --dry-run                Print GPU topology plan for every VLM without launching servers
  -h, --help               Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpus) GPUS="$2"; shift 2 ;;
    --gpu-ids) GPU_IDS="$2"; shift 2 ;;
    --method|--methods) METHODS="$2"; shift 2 ;;
    --split) SPLIT="$2"; shift 2 ;;
    --tier) TIER="$2"; shift 2 ;;
    --models) MODELS_OVERRIDE="$2"; shift 2 ;;
    --output) OUT_DIR="$2"; shift 2 ;;
    --track) TRACK="$2"; shift 2 ;;
    --clock-mode) CLOCK_MODE="$2"; shift 2 ;;
    --robot) ROBOT="$2"; shift 2 ;;
    --max-steps) MAX_STEPS="$2"; shift 2 ;;
    --vlm-interval) VLM_INTERVAL="$2"; shift 2 ;;
    --ids) IDS="$2"; shift 2 ;;
    --stop-on-error) STOP_ON_ERROR=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

# All 14 local multimodal VLMs verified to:
#   (1) exist under /inspire/hdd/global_public/public_models/
#   (2) have vision_config=True & chat_template=True
#   (3) be supported by vLLM 0.19.1 ModelRegistry
#   (4) fit cleanly in TP<=4 on 8x48GB GPUs (leaving 4 dedicated Render GPUs)
ALL_VLMS=(
  "qwen3.5-0.8b"       # 1.6 GB  | Qwen3.5-0.8B               | 4R + 4xTP1
  "qwen3.5-2b"         # 4.2 GB  | Qwen3.5-2B                 | 4R + 4xTP1
  "qwen2.5-vl-3b"      # 7.0 GB  | Qwen2.5-VL-3B-Instruct     | 4R + 4xTP1
  "qwen3.5-4b"         # 8.7 GB  | Qwen3.5-4B                 | 4R + 4xTP1
  "qwen2.5-vl-7b"      # 15.4 GB | Qwen2.5-VL-7B-Instruct     | 4R + 4xTP1
  "qwen3.5-9b"         # 18.0 GB | Qwen3.5-9B                 | 4R + 4xTP1
  "qwen3.6-35b-fp8"    # 34.9 GB | Qwen-3.6-35B-A3B-FP8 (MoE) | 4R + 4xTP1
  "gemma-3-27b"        # 51.1 GB | google/gemma-3-27b-it      | 4R + 2xTP2
  "qwen3.5-27b"        # 51.7 GB | Qwen3.5-27B                | 4R + 2xTP2
  "qwen3.8-27b"        # 51.7 GB | Qwen3.8-27B                | 4R + 2xTP2
  "qwen2.5-vl-32b"     # 63.6 GB | Qwen2.5-VL-32B-Instruct    | 4R + 2xTP2
  "qwen3.6-35b-bf16"   # 67.0 GB | Qwen3.6-35B-A3B (BF16 MoE) | 4R + 2xTP2
  "qwen3.5-122b-fp8"   # 118.4GB | Qwen3.5-122B-A10B-FP8      | 4R + 1xTP4
  "qwen2.5-vl-72b"     # 136.7GB | Qwen2.5-VL-72B-Instruct    | 4R + 1xTP4
)

CORE_VLMS=(
  "qwen2.5-vl-7b"
  "qwen3.5-9b"
  "qwen3.6-35b-fp8"
  "gemma-3-27b"
  "qwen3.5-27b"
  "qwen2.5-vl-32b"
  "qwen3.5-122b-fp8"
  "qwen2.5-vl-72b"
)

if [[ -n "$MODELS_OVERRIDE" ]]; then
  IFS=',' read -ra SELECTED_VLMS <<< "$MODELS_OVERRIDE"
elif [[ "$TIER" == "core" ]]; then
  SELECTED_VLMS=("${CORE_VLMS[@]}")
elif [[ "$TIER" == "all" ]]; then
  SELECTED_VLMS=("${ALL_VLMS[@]}")
else
  echo "Unknown --tier '$TIER' (use 'all' or 'core')" >&2
  exit 1
fi

TS="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="${OUT_DIR:-$ROOT/.eden/results/all_vlms_${SPLIT}_${TS}}"
mkdir -p "$OUT_DIR"

echo "=============================================================================="
echo " CityNav v5 — Multi-VLM Agent-as-Policy Sweep"
echo "=============================================================================="
echo "  GPUs      : $GPUS ${GPU_IDS:+(ids=$GPU_IDS)}"
echo "  Methods   : $METHODS"
echo "  Split     : $SPLIT | clock=$CLOCK_MODE | max_steps=$MAX_STEPS"
echo "  Models (${#SELECTED_VLMS[@]}) : ${SELECTED_VLMS[*]}"
echo "  Output    : $OUT_DIR"
echo "=============================================================================="

source "$ROOT/tools/eden/env.sh"
STATUS_FILE="$OUT_DIR/sweep_status.tsv"
[[ ! -f "$STATUS_FILE" ]] && printf "timestamp\tmodel\tstatus\tduration_s\tout_dir\n" > "$STATUS_FILE"

COMPLETED_DIRS=()
FAILED_MODELS=()

aggregate_all() {
  if (( DRY_RUN )) || (( ${#COMPLETED_DIRS[@]} == 0 )); then
    return 0
  fi
  local rep_dir="$OUT_DIR/all_vlms_report"
  echo ""
  echo "=============================================================================="
  echo " Updating Unified Cross-VLM Leaderboard (${#COMPLETED_DIRS[@]} models) -> $rep_dir"
  echo "=============================================================================="
  PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:${PYTHONPATH:-}:$ROOT" \
    "$EDEN_PY" -m nav_cap.eval.benchmark_metrics \
      --inputs "${COMPLETED_DIRS[@]}" \
      --out-dir "$rep_dir" \
      --title "CityNav v5 All-VLM Agent-as-Policy Leaderboard ($SPLIT · $METHODS)" || true
}

idx=0
total="${#SELECTED_VLMS[@]}"
for m in "${SELECTED_VLMS[@]}"; do
  idx=$((idx + 1))
  safe_tag="${m//\//_}"
  m_out="$OUT_DIR/$safe_tag"
  echo ""
  echo "##############################################################################"
  echo " [$idx/$total] Model: $m -> $m_out"
  echo "##############################################################################"

  # Fast model-level resume: if this model already completed ALL requested methods
  # (every episode has .done + result.json) in a previous 24h job, skip immediately without booting vLLM!
  model_done_marker="$m_out/.model_complete_${SPLIT}_${METHODS//,/_}"
  if (( ! DRY_RUN )) && [[ -f "$model_done_marker" ]]; then
    all_methods_complete=1
    IFS=',' read -ra _m_arr <<< "$METHODS"
    for _meth in "${_m_arr[@]}"; do
      if ! ls "$m_out/$_meth"/.method_complete_"${SPLIT}"_* >/dev/null 2>&1; then
        all_methods_complete=0
        break
      fi
    done
    if (( all_methods_complete )); then
      echo "  [RESUME-SKIP] Model '$m' already 100% completed for $METHODS ($SPLIT)."
      COMPLETED_DIRS+=("$m_out")
      continue
    fi
  fi

  CMD=(
    bash "$ROOT/scripts/run_full_benchmark.sh"
    --gpus "$GPUS"
    --method "$METHODS"
    --vlm-model "$m"
    --split "$SPLIT"
    --robot "$ROBOT"
    --clock-mode "$CLOCK_MODE"
    --max-steps "$MAX_STEPS"
    --vlm-interval "$VLM_INTERVAL"
    --output "$m_out"
  )
  [[ -n "$GPU_IDS" ]] && CMD+=(--gpu-ids "$GPU_IDS")
  [[ -n "$TRACK" ]] && CMD+=(--track "$TRACK")
  [[ -n "$IDS" ]] && CMD+=(--ids "$IDS")
  (( DRY_RUN )) && CMD+=(--dry-run)

  t0="$(date +%s)"
  set +e
  "${CMD[@]}"
  rc=$?
  set -e
  dt=$(( $(date +%s) - t0 ))

  if (( rc == 0 )); then
    all_methods_complete=1
    IFS=',' read -ra _m_arr <<< "$METHODS"
    for _meth in "${_m_arr[@]}"; do
      if ! ls "$m_out/$_meth"/.method_complete_"${SPLIT}"_* >/dev/null 2>&1; then
        all_methods_complete=0
        break
      fi
    done
    if (( ! DRY_RUN && all_methods_complete )); then
      printf "completed=%s\n" "$(date +%F_%T)" > "$model_done_marker"
    fi
    printf "%s\t%s\tOK\t%s\t%s\n" "$(date +%F_%T)" "$m" "$dt" "$m_out" >> "$STATUS_FILE"
    COMPLETED_DIRS+=("$m_out")
    aggregate_all
  else
    echo "  [WARN] Model '$m' failed with exit code $rc after ${dt}s (see $m_out/_logs/)" >&2
    printf "%s\t%s\tFAIL(%d)\t%s\t%s\n" "$(date +%F_%T)" "$m" "$rc" "$dt" "$m_out" >> "$STATUS_FILE"
    FAILED_MODELS+=("$m")
    if (( STOP_ON_ERROR )); then
      echo "  [ABORT] --stop-on-error set; stopping sweep." >&2
      exit "$rc"
    fi
  fi

  if (( ! DRY_RUN && idx < total )); then
    sleep 5
  fi
done

aggregate_all

echo ""
echo "=============================================================================="
echo " Multi-VLM Sweep Complete: $((total - ${#FAILED_MODELS[@]}))/$total succeeded"
if (( ${#FAILED_MODELS[@]} > 0 )); then
  echo " Failed models: ${FAILED_MODELS[*]}"
fi
echo " Status log  : $STATUS_FILE"
(( ! DRY_RUN )) && echo " Leaderboard : $OUT_DIR/all_vlms_report/leaderboard.md"
echo "=============================================================================="
