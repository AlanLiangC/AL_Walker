#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
export PYTHONPATH="$CITYNAV_EDEN_ROOT/baselines/python:$CITYNAV_EDEN_ROOT/social/python:$PYTHONPATH:."
# Load the NavGPT overlay before NumPy and SciPy are imported by the runner.
case " $* " in
  *" --policy navgpt3-vla "*|*" --policy=navgpt3-vla "*)
    export PYTHONPATH="$CITYNAV_EDEN_ROOT/baselines/navgpt3-python:$PYTHONPATH"
    ;;
esac
export MPLBACKEND=Agg
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export OPENBLAS_NUM_THREADS="${CITYNAV_BASELINE_BLAS_THREADS:-1}"
exec "$EDEN_PY" -m nav_baselines.runner "$@"
