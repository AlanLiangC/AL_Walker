#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH:."
export COAP_VISION_ASYNC="${COAP_VISION_ASYNC:-1}"
export COAP_VISION_GPU="${COAP_VISION_GPU:-3}"
export COAP_BASELINE_DEVICE="${COAP_BASELINE_DEVICE:-cuda:2}"
export COAP_AUX_VLM_URL="${COAP_AUX_VLM_URL:-http://127.0.0.1:8878/v1}"
export COAP_AUX_VLM_MODEL="${COAP_AUX_VLM_MODEL:-gpt-roam-qwen}"
exec "$EDEN_PY" nav_cap/web/server.py \
  --host "${COAP_WEB_HOST:-0.0.0.0}" \
  --port "${COAP_WEB_PORT:-8790}" \
  --endpoint "${COAP_RENDER_ENDPOINT:-http://127.0.0.1:8771}" \
  --vlm-url "${COAP_VLM_URL:-http://127.0.0.1:8878/v1}" \
  --vlm-model "${COAP_VLM_MODEL:-gpt-roam-qwen}" "$@"
