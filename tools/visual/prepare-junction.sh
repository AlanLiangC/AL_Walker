#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source tools/eden/env.sh
if [ ! -x "$EDEN_PY" ] || [ ! -d "$PYTHONPATH/aiortc" ]; then
  bash tools/eden/prepare.sh env
fi
episode="${1:-boulevard-09-x06}"
style="${2:-assets/visual/rain-junction.json}"
if [[ "$episode" != --runtime && ! "$episode" =~ ^[a-z]+-[0-9]{2}-[ex][0-9]{2}$ ]]; then
  >&2 echo "Expected a CityNav Episode ID"
  exit 2
fi
runtime="$CITYNAV_EDEN_ROOT/junction"
mkdir -p "$runtime/python" "$runtime/usd" "$runtime/wheels"
if [ ! -d "$runtime/python/ovrtx-0.7.0.1794596436.dist-info" ]; then
  wheel="$runtime/wheels/ovrtx-0.7.0.1794596436-py3-none-manylinux_2_35_x86_64.whl"
  if [ -s "$wheel" ]; then
    "$EDEN_PY" -m pip install --no-deps --no-index --target "$runtime/python" "$wheel"
  else
    "$EDEN_PY" -m pip install --target "$runtime/python" --index-url https://pypi.org/simple \
      --extra-index-url https://pypi.nvidia.com 'ovrtx==0.7.0.1794596436'
  fi
fi
if [ ! -d "$runtime/python/ovstage-0.4.0.1794520352.dist-info" ]; then
  "$EDEN_PY" -m pip install --target "$runtime/python" --index-url https://pypi.org/simple 'ovstage==0.4.0.1794520352'
fi
if [ ! -d "$runtime/usd/usd_core-26.11.dist-info" ]; then
  "$EDEN_PY" -m pip install --target "$runtime/usd" --index-url https://pypi.org/simple 'usd-core==26.11'
fi
if [ "$episode" = --runtime ]; then
  exit 0
fi
scene="$runtime/$episode"
frontage=()
if "$EDEN_PY" -c 'import json,sys; sys.exit(not bool(json.load(open(sys.argv[1])).get("storefronts")))' "$style"; then
  frontage=(--frontage)
fi
node tools/visual/export-scene.mjs "$episode" "$scene" --pbr "${frontage[@]}"
cp "$style" "$scene/style.json"
PYTHONPATH="$runtime/usd:$PYTHONPATH" "$EDEN_PY" tools/visual/rtx-stage.py \
  "$scene/scene.json" "$scene/style.json" "$scene/junction.usdc"
