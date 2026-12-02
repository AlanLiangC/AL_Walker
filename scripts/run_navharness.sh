#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/baselines/python:$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH:."
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
exec "$EDEN_PY" -m nav_baselines.navharness "$@"
