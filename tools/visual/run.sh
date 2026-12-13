#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source tools/eden/env.sh
episode="${CITYNAV_JUNCTION_EPISODE:-boulevard-09-x06}"
junction="$CITYNAV_EDEN_ROOT/junction"
unreal="$(realpath -m -- "${CITYNAV_UE_ROOT:-../../pure_projects/UE_5.9.0-preview-2}")"
ue_module="$CITYNAV_EDEN_ROOT/unreal/project/Binaries/Linux/libUnrealEditor-CityNavUE.so"
native_root="$CITYNAV_EDEN_ROOT/carla"
prepare_ue() {
  if [ ! -s "$ue_module" ] || [ -n "$(find tools/visual/unreal -type f -newer "$ue_module" -print -quit)" ]; then
    bash tools/visual/prepare-ue.sh
  fi
}
rtx_ready() {
  [ -d "$junction/python/ovrtx" ] && [ -d "$junction/python/ovstage" ] && [ -d "$junction/usd/pxr" ]
}
if { [ "${1:-}" = --native ] || [ "${1:-}" = --unreal ] || [ "$#" -eq 0 ]; } &&
   [ -s "$native_root/map.json" ] && [ -s "$native_root/python/carla-1.0.dist-info/METADATA" ]; then
  if [ "$#" -gt 0 ]; then shift; fi
  legacy=()
  if [ -s "$ue_module" ] && [ -x "$unreal/Engine/Binaries/Linux/UnrealEditor" ]; then
    prepare_ue
    legacy=(--photo-unreal "$unreal")
  fi
  exec bash tools/eden/run.sh passthrough --port 8771 --photo-native-city "$native_root" \
    "${legacy[@]}" --photo-gpu "${CITYNAV_VISUAL_GPU:-3}" \
    --initial-episode "${CITYNAV_JUNCTION_EPISODE:-native-01-s01}" --initial-renderer city-native "$@"
fi
if [ "${1:-}" = --native ]; then
  printf 'Prepare the native city first: bash tools/visual/prepare-native-city.sh\n' >&2
  exit 1
fi
if [ "${1:-}" = --junction ]; then
  shift
  if ! rtx_ready || [ ! -x "$EDEN_PY" ] || [ ! -d "$PYTHONPATH/aiortc" ]; then
    bash tools/visual/prepare-junction.sh --runtime
  fi
  exec bash tools/eden/run.sh passthrough --port 8771 --photo-rtx-catalog "$junction" \
    --initial-episode "$episode" --initial-renderer city-rtx "$@"
fi
if [ "${1:-}" = --unreal ] || [ "${1:-}" = --unreal-legacy ]; then
  shift
  episode="${CITYNAV_JUNCTION_EPISODE:-boulevard-01-e02}"
  prepare_ue
  comparison=()
  if rtx_ready; then comparison=(--photo-rtx-catalog "$junction"); fi
  exec bash tools/eden/run.sh passthrough --port 8771 --photo-unreal "$unreal" "${comparison[@]}" \
    --initial-episode "$episode" --initial-renderer city-ue "$@"
fi
runtime="$CITYNAV_EDEN_ROOT/visual"
blender="$runtime/bin/blender-4.5.17-linux-x64/blender"
scene="$runtime/scenes/office-09/scene.json"
if [ ! -x "$blender" ]; then
  >&2 echo "Install Blender 4.5.17 under $runtime/bin"
  exit 1
fi
if [ ! -s "$scene" ] || [ "$scene" -ot tools/visual/export-scene.mjs ]; then
  node tools/visual/export-scene.mjs office-09-x05 "$(dirname "$scene")"
fi
export BLENDER_USER_RESOURCES="$runtime/cache/blender"
export OPTIX_CACHE_PATH="$XDG_CACHE_HOME/optix"
mkdir -p "$BLENDER_USER_RESOURCES" "$OPTIX_CACHE_PATH"
profile="${CITYNAV_VISUAL_PROFILE:-}"
if [ -z "$profile" ]; then
  if [ -d "$CITYNAV_EDEN_ROOT/realtime/python/sageattention" ]; then profile=ada-live-864-fast
  else profile=ada-live-fp8
  fi
fi
args=("$@")
if rtx_ready; then
  args+=(--photo-rtx-catalog "$junction")
fi
if [ -s "$ue_module" ] && [ -x "$unreal/Engine/Binaries/Linux/UnrealEditor" ]; then
  prepare_ue
  args+=(--photo-unreal "$unreal")
fi
if [[ "$profile" != passthrough && " $* " != *" --gpu "* && " $* " != *" --gpu="* ]]; then
  args+=(--gpu "${CITYNAV_VISUAL_STREAM_GPU:-3}")
fi
if [ -s "$CITYNAV_EDEN_ROOT/world/alternatives/models/regen/flux.pth" ] &&
   [[ " $* " != *" --regen-gpu "* && " $* " != *" --regen-gpu="* ]]; then
  args+=(--regen-gpu "${CITYNAV_REGEN_GPU:-1}")
fi
export CITYNAV_COSMOS_GPU="${CITYNAV_COSMOS_GPU:-2}"
exec bash tools/eden/run.sh "$profile" --port 8771 --photo-blender "$blender" \
  --photo-scene "$scene" --photo-style assets/visual/office-day.json \
  --photo-generative assets/visual/generative.json --reference-world \
  --public-models "${CITYNAV_PUBLIC_MODELS:-/inspire/hdd/global_public/public_models}" "${args[@]}"
