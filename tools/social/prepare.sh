#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source tools/eden/env.sh
uv pip install --python "$EDEN_PY" --target "$CITYNAV_EDEN_ROOT/social/python" \
  --no-deps --requirement services/social/requirements.lock
