#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh

RENDER_DIR="$CITYNAV_EDEN_ROOT/abotn_bench/ABot-Navigation/render_server"
RENDER_SITE="$CITYNAV_EDEN_ROOT/abotn_bench/render-site"
SCENES_ROOT="${ABOTN_SCENES_ROOT:-$CITYNAV_EDEN_ROOT/abotn_bench/scenes_unified}"
PORT="${ABOTN_RENDER_PORT:-7036}"
GPUS="${ABOTN_RENDER_GPUS:-0}"
MAX_SCENES_PER_GPU="${ABOTN_MAX_SCENES_PER_GPU:-2}"
RENDER_SCALE="${ABOTN_RENDER_SCALE:-1.0}"

export PYTHONPATH="$RENDER_SITE:$RENDER_DIR:$PYTHONPATH"
export NO_PROXY="${NO_PROXY:+$NO_PROXY,}localhost,127.0.0.1,::1"
export PYTHONUNBUFFERED=1

cd "$RENDER_DIR"
exec "$EDEN_PY" render_sim_dynamic.py \
  --port "$PORT" \
  --gpus "$GPUS" \
  --max_scenes_per_gpu "$MAX_SCENES_PER_GPU" \
  --render_scale "$RENDER_SCALE" \
  --scenes_root "$SCENES_ROOT" "$@"
