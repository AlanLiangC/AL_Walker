#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH:."
export COAP_VISION_ASYNC="${COAP_VISION_ASYNC:-1}"
export COAP_VISION_GPU="${COAP_VISION_GPU:-1}"
exec "$EDEN_PY" nav_cap/web/server.py \
  --host "${COAP_WEB_HOST:-0.0.0.0}" \
  --port "${COAP_WEB_PORT:-8790}" \
  --endpoint "${COAP_RENDER_ENDPOINT:-http://127.0.0.1:8771}" \
  --vlm-url "${COAP_VLM_URL:-http://127.0.0.1:8000/v1}" \
  --vlm-model "${COAP_VLM_MODEL:-coap-architect}" "$@"
