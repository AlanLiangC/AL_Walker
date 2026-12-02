#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
baseline_root="$CITYNAV_EDEN_ROOT/baselines"
mkdir -p "$baseline_root"/{src,python,checkpoints}
export PYTHONPATH="$baseline_root/python:$PYTHONPATH"

checkout_source() {
  local name="$1" url="$2" revision="$3" repo="$baseline_root/src/$1"
  if [[ ! -d "$repo/.git" ]]; then
    git clone --depth 1 "$url" "$repo"
    if [[ "$(git -C "$repo" rev-parse HEAD)" != "$revision" ]]; then
      git -C "$repo" fetch --depth 1 origin "$revision"
      git -C "$repo" switch --detach "$revision"
    fi
  fi
  if [[ "$(git -C "$repo" rev-parse HEAD)" != "$revision" ]]; then
    printf 'Expected %s at %s (%s)\n' "$name" "$repo" "$revision" >&2
    return 1
  fi
}

checkout_source PythonRobotics https://github.com/AtsushiSakai/PythonRobotics.git ef64608ceb0012f2a0b3d532fddc80243e807cfa
checkout_source Python-RVO2 https://github.com/mit-acl/Python-RVO2.git 56b245132ea104ee8a621ddf65b8a3dd85028ed2
checkout_source pytorch_mppi https://github.com/UM-ARM-Lab/pytorch_mppi.git e04a569cd4215e705f9013145c496fc59cb25ed6
checkout_source VLMnav https://github.com/Jirl-upenn/VLMnav.git 82d59684c15a6694ea73b969e76a57157c8740b8
checkout_source visualnav-transformer https://github.com/robodhruv/visualnav-transformer.git dca79815b704e5aa9c6bdc3082351f9e3b2848c2
checkout_source diffusion_policy https://github.com/real-stanford/diffusion_policy.git 5ba07ac6661db573af695b419a7947ecb704690f

# Use the existing CityNav Torch, torchvision, diffusers, SciPy and OpenCV runtime.
uv pip install --python "$EDEN_PY" --target "$baseline_root/python" --no-deps \
  matplotlib==3.11.2 efficientnet-pytorch==0.7.1 gdown==6.5.2 arm-pytorch-utilities==0.5.0 \
  pytorch-seed==0.2.0 warmup-scheduler==0.3 Cython==3.3.2 setuptools==84.2.1 \
  cycler==0.12.1 contourpy==1.4.0 \
  fonttools==4.69.1 kiwisolver==1.5.1 pyparsing==3.3.3 beautifulsoup4==4.15.0 soupsieve==4.1.3 PySocks==1.7.1

orca_source="$baseline_root/src/Python-RVO2"
cmake -S "$orca_source" -B "$orca_source/build/RVO2" -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_BUILD_TYPE=Release
cmake --build "$orca_source/build/RVO2" --parallel 8
(cd "$orca_source" && "$EDEN_PY" setup.py build_ext --build-lib "$baseline_root/python")

if [[ "${1:-}" == --weights ]]; then
  fetch_weight() {
    local name="$1" drive_id="$2" digest="$3" path="$baseline_root/checkpoints/$1.pth"
    if [[ -f "$path" ]] && printf '%s  %s\n' "$digest" "$path" | sha256sum --check --status; then
      printf 'Verified %s\n' "$name"
      return
    fi
    "$EDEN_PY" -m gdown --no-cookies --continue "$drive_id" -O "$path"
    printf '%s  %s\n' "$digest" "$path" | sha256sum --check
  }

  fetch_weight gnm 1bzCPd_OsXjS2aGPTQladbI8ImxLZwrQh 4b03e0255f8a547290d4079f4e7d610ff69987122f17e019bd36684c08b3ee95 & gnm_pid=$!
  fetch_weight vint 1ckrceGb5m_uUtq3pD8KHwnqtJgPl6kF5 155fd72de2e98ae0e2fef9404072e1aefa79dae5f7f2411d4bcf7e384b83aa1f & vint_pid=$!
  fetch_weight nomad 1YJhkkMJAYOiKNyCaelbS_alpUpAJsOUb 70f79b8262527e20e56ced64a3e3d7ef91855bc9e7c3fa348d78edcb83c6a333 & nomad_pid=$!
  status=0
  for pid in "$gnm_pid" "$vint_pid" "$nomad_pid"; do
    wait "$pid" || status=1
  done
  exit "$status"
fi
