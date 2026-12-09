#!/usr/bin/env bash
# ==============================================================================
# CityNav v5 — Sweep ALL Locally Testable Pure-Text LLMs (`llm-agent`)
# ==============================================================================
# Runs pure-text `llm-agent` (headless zero-GT physical perception, ZERO Render
# GPUs needed -> 100% of all 8 GPUs dedicated to vLLM replicas + up to 48
# concurrent CPU physics workers via continuous batching!) across every local
# pure-text LLM verified compatible with vLLM 0.19.1 + 8x48GB GPUs.
#
# Supports 3-level automatic 24h-cutoff resume (Model -> Method -> Episode) and
# incrementally updates one unified Markdown + LaTeX leaderboard.
#
# Examples:
#   # Dry-run topology check across all 20 verified pure-text LLMs
#   bash scripts/run_all_llm_agents.sh --gpus 8 --split test --dry-run
#
#   # Full test sweep across all 20 verified pure-text LLMs (500 test eps each)
#   bash scripts/run_all_llm_agents.sh --gpus 8 --split test --output .eden/results/full_test_all_llms
#
#   # Curated 12-model flagship/reasoning core sweep
#   bash scripts/run_all_llm_agents.sh --gpus 8 --tier core --split test --output .eden/results/full_test_core_llms
#
#   # Enable Qwen3 explicit <think> reasoning mode
#   bash scripts/run_all_llm_agents.sh --gpus 8 --tier core --thinking --split test --output .eden/results/full_test_llms_think
# ==============================================================================   "deepseek-r1-70b"

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

GPUS=8
GPU_IDS=""
METHODS="llm-agent"
SPLIT="test"
TIER="all"          # all (20 LLMs) | core (12 representative/reasoning LLMs)
MODELS_OVERRIDE=""
OUT_DIR=""
TRACK=""
CLOCK_MODE="step-locked"
ROBOT="go2"
MAX_STEPS=3000
VLM_INTERVAL="0.8"
IDS=""
THINKING=0
DRY_RUN=0
STOP_ON_ERROR=0

usage() {
  cat <<EOF
Usage: bash scripts/run_all_llm_agents.sh [options]

Options:
  --gpus N                 Number of GPUs (default: 8; 100% allocated to vLLM!)
  --gpu-ids 0,1,...        Explicit GPU indices
  --method LIST            Agent methods (default: llm-agent)
  --split NAME             Dataset split: test | validation | train (default: test)
  --tier all|core          Model sweep tier (default: all = 20 verified LLMs; core = 12 key/reasoning LLMs)
  --models M1,M2,...       Explicit comma-separated list of model aliases/paths (overrides --tier)
  --output DIR             Root output directory (default: .eden/results/all_llms_<split>_<ts>)
  --track TRACK            Override eval track (auto|track-a|track-b|track-c)
  --clock-mode MODE        step-locked (default) | realtime
  --robot NAME             go2 (default) | b2 | g1
  --max-steps N            Max steps per episode (default: 3000)
  --vlm-interval SEC       LLM query interval seconds (default: 0.8)
  --thinking               Enable <think> chain-of-thought for hybrid thinking models like Qwen3
                           (DeepSeek-R1-Distill models always run with thinking + max_tokens=768)
  --ids EP1,EP2,...        Optional explicit episode IDs (for mini verification)
  --stop-on-error          Abort sweep immediately if any model fails (default: log & continue)
  --dry-run                Print GPU topology plan for every LLM without launching servers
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
    --thinking) THINKING=1; shift ;;
    --ids) IDS="$2"; shift 2 ;;
    --stop-on-error) STOP_ON_ERROR=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

# All 20 local pure-text Instruct/Chat/Reasoning LLMs verified to:
#   (1) exist under /inspire/hdd/global_public/public_models/
#   (2) have chat_template=True & no vision_config
#   (3) be supported by vLLM 0.19.1 ModelRegistry
#   (4) fit cleanly on 8x48GB RTX 4090 (up to TP=8 since llm-agent uses 0 Render GPUs!)
ALL_LLMS=(
  "qwen2.5-0.5b"       #   0.9 GB | Qwen2.5-0.5B-Instruct               | 8xTP1
  "qwen2.5-3b"         #   5.7 GB | Qwen2.5-3B-Instruct                 | 8xTP1
  "qwen2.5-7b"         #  14.2 GB | Qwen2.5-7B-Instruct                 | 8xTP1
  "qwen2.5-coder-7b"   #  14.2 GB | Qwen2.5-Coder-7B-Instruct           | 8xTP1
  "llama-3.1-8b"       #  15.0 GB | Llama-3.1-8B-Instruct               | 8xTP1
  "qwen3-8b"           #  15.3 GB | Qwen3-8B                            | 8xTP1
  "qwen2.5-14b"        #  27.5 GB | Qwen2.5-14B-Instruct                | 8xTP1
  "qwen3-14b"          #  27.5 GB | Qwen3-14B                           | 8xTP1
  "qwen3-30b-a3b"      #  56.9 GB | Qwen3-30B-A3B-Instruct-2507 (MoE)   | 4xTP2
  "glm-4-32b"          #  60.7 GB | GLM-4-32B-0414                      | 4xTP2
  "qwen2.5-32b"        #  61.0 GB | Qwen2.5-32B-Instruct                | 4xTP2
  "qwen3-32b"          #  61.0 GB | Qwen3-32B                           | 4xTP2
  "deepseek-r1-32b"    #  61.0 GB | DeepSeek-R1-Distill-Qwen-32B        | 4xTP2
  "glm-4.5-air-fp8"    # 104.8 GB | GLM-4.5-Air-FP8 (MoE)               | 2xTP4
  "deepseek-r1-70b"    # 131.4 GB | DeepSeek-R1-Distill-Llama-70B       | 2xTP4
  "llama-3.1-70b"      # 131.4 GB | Llama-3.1-70B-Instruct              | 2xTP4
  "llama-3.3-70b"      # 131.4 GB | Llama-3.3-70B-Instruct              | 2xTP4
  "qwen2.5-72b"        # 135.4 GB | Qwen2.5-72B-Instruct                | 2xTP4
  "qwen3-next-80b"     # 151.5 GB | Qwen3-Next-80B-A3B-Instruct (MoE)   | 2xTP4
  "minimax-m2.5"       # 214.3 GB | MiniMax-M2.5 (FP8 MoE)              | 1xTP8
  "qwen3-235b-fp8"     # 220.2 GB | Qwen3-235B-A22B-Instruct-2507-FP8   | 1xTP8
)

CORE_LLMS=(
  "qwen2.5-7b"
  "llama-3.1-8b"
  "qwen3-8b"
  "qwen3-14b"
  "qwen3-30b-a3b"
  "glm-4-32b"
  "qwen3-32b"
  "deepseek-r1-32b"
  "glm-4.5-air-fp8"
  "llama-3.3-70b"
  "qwen3-next-80b"
  "minimax-m2.5"
  "qwen3-235b-fp8"
)

if [[ -n "$MODELS_OVERRIDE" ]]; then
  IFS=',' read -ra SELECTED_LLMS <<< "$MODELS_OVERRIDE"
elif [[ "$TIER" == "core" ]]; then
  SELECTED_LLMS=("${CORE_LLMS[@]}")
elif [[ "$TIER" == "all" ]]; then
  SELECTED_LLMS=("${ALL_LLMS[@]}")
else
  echo "Unknown --tier '$TIER' (use 'all' or 'core')" >&2
  exit 1
fi

export VLM_ENABLE_THINKING="$THINKING"

TS="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="${OUT_DIR:-$ROOT/.eden/results/all_llms_${SPLIT}_${TS}}"
mkdir -p "$OUT_DIR"

echo "=============================================================================="
echo " CityNav v5 — Pure-Text Reasoning LLM Agent-as-Policy Sweep (0 Render GPUs)"
echo "=============================================================================="
echo "  GPUs      : $GPUS ${GPU_IDS:+(ids=$GPU_IDS)} (100% allocated to vLLM)"
echo "  Methods   : $METHODS | thinking=$THINKING"
echo "  Split     : $SPLIT | clock=$CLOCK_MODE | max_steps=$MAX_STEPS"
echo "  Models (${#SELECTED_LLMS[@]}) : ${SELECTED_LLMS[*]}"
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
  local rep_dir="$OUT_DIR/all_llms_report"
  echo ""
  echo "=============================================================================="
  echo " Updating Unified Cross-LLM Leaderboard (${#COMPLETED_DIRS[@]} models) -> $rep_dir"
  echo "=============================================================================="
  PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:${PYTHONPATH:-}:$ROOT" \
    "$EDEN_PY" -m nav_cap.eval.benchmark_metrics \
      --inputs "${COMPLETED_DIRS[@]}" \
      --out-dir "$rep_dir" \
      --title "CityNav v5 All-LLM Agent-as-Policy Leaderboard ($SPLIT · $METHODS)" || true
}

idx=0
total="${#SELECTED_LLMS[@]}"
for m in "${SELECTED_LLMS[@]}"; do
  idx=$((idx + 1))
  safe_tag="${m//\//_}"
  m_out="$OUT_DIR/$safe_tag"
  echo ""
  echo "##############################################################################"
  echo " [$idx/$total] LLM: $m -> $m_out"
  echo "##############################################################################"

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
      echo "  [RESUME-SKIP] LLM '$m' already 100% completed for $METHODS ($SPLIT)."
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
    echo "  [WARN] LLM '$m' failed with exit code $rc after ${dt}s (see $m_out/_logs/)" >&2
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
echo " Pure-Text LLM Sweep Complete: $((total - ${#FAILED_MODELS[@]}))/$total succeeded"
if (( ${#FAILED_MODELS[@]} > 0 )); then
  echo " Failed models: ${FAILED_MODELS[*]}"
fi
echo " Status log  : $STATUS_FILE"
(( ! DRY_RUN )) && echo " Leaderboard : $OUT_DIR/all_llms_report/leaderboard.md"
echo "=============================================================================="
