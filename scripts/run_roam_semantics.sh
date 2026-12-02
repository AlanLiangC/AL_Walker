#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
baseline_root="$CITYNAV_EDEN_ROOT/baselines"
export PYTHONPATH="$baseline_root/roam-python:$baseline_root/python:$baseline_root/src/ROAM/vlm_nav:$PYTHONPATH:."
export MPLBACKEND=Agg
export WANDB_MODE=disabled
export OPENAI_BASE_URL="${ROAM_VLM_URL:-http://127.0.0.1:8878/v1}"
export OPENAI_API_KEY="${ROAM_VLM_API_KEY:-citynav-local}"
exec env -u ALL_PROXY -u all_proxy "$EDEN_PY" -m nav_baselines.roam "$@"
