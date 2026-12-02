#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
baseline_root="$CITYNAV_EDEN_ROOT/baselines"
zoo="$baseline_root/src/Navigation-Model-Zoo"
release=https://huggingface.co/UCLA-VAIL/Navigation-Model-Zoo-Public/resolve/af52d30827b32f694c08e6232abd7ca7c75a5969
cuda=0
x_navdp=0
roam=0
for option in "$@"; do
  case "$option" in
    --cuda) cuda=1 ;;
    --x-navdp) x_navdp=1 ;;
    --roam) roam=1 ;;
    *) printf 'Usage: %s [--cuda] [--x-navdp] [--roam]\n' "$0" >&2; exit 2 ;;
  esac
done
mkdir -p "$baseline_root/python" "$zoo"

uv pip install --python "$EDEN_PY" --target "$baseline_root/python" --no-deps \
  onnxruntime==1.23.2 flatbuffers==25.9.23
if (( cuda )); then
  uv pip install --python "$EDEN_PY" --target "$baseline_root/onnx-cuda" --no-deps onnxruntime-gpu==1.23.2
fi

fetch_weight() {
  local url="$1" path="$2" digest="$3"
  if [[ -f "$path" ]] && printf '%s  %s\n' "$digest" "$path" | sha256sum --check --status; then
    printf 'Verified %s\n' "$path"
    return
  fi
  curl --fail --location --silent --show-error --retry 3 --connect-timeout 15 \
    --continue-at - "$url" --output "$path.download"
  if ! printf '%s  %s\n' "$digest" "$path.download" | sha256sum --check; then
    rm -f -- "$path.download"
    return 1
  fi
  mv "$path.download" "$path"
}

fetch_model() {
  local folder="$1" onnx="$2" digest="$3" metadata="$4"
  local directory="$zoo/$folder"
  local path="$directory/$onnx" file
  mkdir -p "$directory"
  for file in "$metadata" inference.py; do
    if [[ ! -s "$directory/$file" ]]; then
      curl --fail --location --silent --show-error --retry 3 --connect-timeout 15 \
        "$release/$folder/$file" --output "$directory/$file.tmp"
      mv "$directory/$file.tmp" "$directory/$file"
    fi
  done
  fetch_weight "$release/$folder/$onnx?download=true" "$path" "$digest"
}

checkout_source() {
  local source="$baseline_root/src/$1" url="$2" revision="$3"
  if [[ ! -d "$source/.git" ]]; then
    git clone --depth 1 "$url" "$source"
    if [[ "$(git -C "$source" rev-parse HEAD)" != "$revision" ]]; then
      git -C "$source" fetch --depth 1 origin "$revision"
      git -C "$source" switch --detach "$revision"
    fi
  fi
  if [[ "$(git -C "$source" rev-parse HEAD)" != "$revision" ]]; then
    printf 'Expected %s at %s\n' "$revision" "$source" >&2
    return 1
  fi
}

fetch_model FlowPilot_Official flowpilot_dst_dune_vitb14_streaming_point_goal.onnx \
  e046904a7d045638c2a68b7a08be41abe950d90f3ec5c09ba43e08d8814e2cda model_info_point_goal.yaml & flowpilot_pid=$!
fetch_model CityWalker_PG_Official citywalker.onnx \
  e97279414bcb71d258ccf7b7610bee5c1c32bf02d722de55a5b63d430eb370b5 model_info.yaml & citywalker_pid=$!
fetch_model MBRA_PG_Official mbra.onnx \
  fc42919737964d9c4db9428d8a836ad9d95007f1a41fcf5cf95526e1042f17a5 model_info.yaml & mbra_pid=$!
fetch_model S2E s2e.onnx \
  ee1410ab55a54946cf25323e82b3be2a8cb106e2ccb2ad878e7638839686108a model_info.yaml & s2e_pid=$!
status=0
for pid in "$flowpilot_pid" "$citywalker_pid" "$mbra_pid" "$s2e_pid"; do
  wait "$pid" || status=1
done
if (( status )); then exit "$status"; fi

if (( x_navdp || roam )); then
  uv pip install --python "$EDEN_PY" --target "$baseline_root/python" --no-deps \
    matplotlib==3.11.2 cycler==0.12.1 contourpy==1.4.0 fonttools==4.69.1 kiwisolver==1.5.0 pyparsing==3.3.3
fi
if (( x_navdp )); then
  checkout_source NavDP https://github.com/InternRobotics/NavDP.git bff5eb8857f50e082243fb455d312409daabc3aa
  mkdir -p "$baseline_root/checkpoints"
  fetch_weight "https://huggingface.co/InternRobotics/X-NavDP/resolve/7cee38a8d8308874d2b8488783c612f42060ac41/x-navdp_posttrain.ckpt?download=true" \
    "$baseline_root/checkpoints/x-navdp_posttrain.ckpt" 267089a81bbbe7a913debda6603f3f1b66a79520370ce953b2d888d793b89f24
fi
if (( roam )); then
  checkout_source ROAM https://github.com/leggedrobotics/roam.git 0c34cee71be4b2ba12016c70924fef50c0b94c54
  uv pip install --python "$EDEN_PY" --target "$baseline_root/roam-python" \
    openai==2.54.0 pydantic==2.14.4 ruamel.yaml==0.19.1
fi
