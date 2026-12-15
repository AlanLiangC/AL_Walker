#!/usr/bin/env bash
# Compatibility entry point. The active policy now lives in the main tree.
set -euo pipefail
echo "Using the current CoCo policy via scripts/run_citynav_8gpu.sh" >&2
exec bash "$(dirname "$0")/run_citynav_8gpu.sh" "$@"
