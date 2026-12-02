#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh
runtime="$CITYNAV_EDEN_ROOT/baselines"
mkdir -p "$runtime/src" "$runtime/checkpoints"

checkout() {
  local path="$runtime/src/$1" origin="$2" revision="$3"
  if [[ ! -d "$path/.git" ]]; then
    git clone --depth 1 "$origin" "$path"
    if [[ "$(git -C "$path" rev-parse HEAD)" != "$revision" ]]; then
      git -C "$path" fetch --depth 1 origin "$revision"
      git -C "$path" switch --detach FETCH_HEAD
    fi
  fi
  if [[ "$(git -C "$path" rev-parse HEAD)" != "$revision" ]]; then
    printf 'Expected revision %s in %s\n' "$revision" "$path" >&2
    return 1
  fi
}

install_socialnav() {
  checkout SocialNav https://github.com/AMAP-EAI/SocialNav.git b958f0683521a024d14d183593750bddac7f75b5
  uv pip install --python "$EDEN_PY" --target "$runtime/socialnav-python" --no-deps \
    torchcfm==1.0.7 jsonlines==4.0.0 pandas==2.3.3 python-dateutil==2.9.0.post0 \
    pytz tzdata tokenizers==0.22.2 pot torchdiffeq absl-py
  local target="$runtime/checkpoints/socialnav"
  local modelscope=https://www.modelscope.cn/models/zjugyn/SocialNav-Qwen2.5-VL-SAFE-GRPO/resolve/master
  mkdir -p "$target"
  local file
  for file in config.json generation_config.json special_tokens_map.json added_tokens.json tokenizer.json \
    tokenizer_config.json vocab.json merges.txt preprocessor_config.json chat_template.jinja model.safetensors.index.json; do
    if [[ ! -s "$target/$file" ]]; then
      curl -fsSL --retry 3 "$modelscope/$file" -o "$target/$file.part"
      mv "$target/$file.part" "$target/$file"
    fi
  done
  (
    cd "$target"
    local digest file
    while read -r digest file; do
      if [[ ! -f "$file" ]]; then
        curl -fsSL --retry 3 --continue-at - "$modelscope/$file" -o "$file.download"
        printf '%s  %s\n' "$digest" "$file.download" | sha256sum --check
        mv "$file.download" "$file"
      fi
      printf '%s  %s\n' "$digest" "$file" | sha256sum --check
    done <<'CHECKSUMS'
268ab090cdb68476c19d258409554bdce31afd6bd9454701467b3be4b2f1f237 model-00001-of-00002.safetensors
3dd23ee3ce57534dd0c96bdfc6a8896ebb6e0b88b8df13ce2336d13a66a03d33 model-00002-of-00002.safetensors
CHECKSUMS
  )
}

install_navharness() {
  checkout NavHarness https://github.com/billzhao1030/NavHarness.git 9a4c12f820631b6a17576651180a5cbddd079264
  uv pip install --python "$EDEN_PY" --target "$runtime/navharness-python" mcp==1.26.0
}

install_navgpt3() {
  checkout NavGPT-3 https://github.com/metacognitionai/NavGPT-3.git f71232985b8a2edd2e2b57cc751f679c2f2b51b7
  uv pip install --python "$EDEN_PY" --target "$runtime/navgpt3-python" \
    transformers==5.18.0 numpy-quaternion==2024.0.13
  local target="$runtime/checkpoints/navgpt3"
  local sums
  sums=$(cat <<'CHECKSUMS'
e1e6223794d39b5c8436c8b975250fca2d20318ce22761a48732166d32f9cc94  model-00001-of-00002.safetensors
d0b54c199690cba9ea6a81af2a05cb24f34014971cfea601d07c351ade9783f8  model-00002-of-00002.safetensors
CHECKSUMS
  )
  if [[ -s "$target/model.safetensors.index.json" && -s "$target/config.json" && -s "$target/tokenizer.json" ]] &&
     (cd "$target" && sha256sum --check --status <<< "$sums"); then
    printf 'Verified NavGPT3-4B in %s\n' "$target"
    return
  fi
  if ! command -v hf >/dev/null; then
    printf 'Install the Hugging Face CLI with uv tool install huggingface_hub.\n' >&2
    return 1
  fi
  hf download Metacognition-AI/NavGPT3-4B --revision 782538e69e5e04bd2b10d90ea083ab9e51031424 --local-dir "$target"
  (cd "$target" && sha256sum --check <<< "$sums")
}

install_roam_san() {
  checkout SAN https://github.com/mktk1117/SAN.git a449691fd87a97e180b50fb4cae78708e1bde040
  checkout detectron2 https://github.com/facebookresearch/detectron2.git d1e04565d3bec8719335b88be9e9b961bf3ec464
  uv pip install --python "$EDEN_PY" --target "$runtime/san-python" --no-deps \
    fvcore==0.1.5.post20221221 iopath==0.1.10 open_clip_torch==2.16.0 timm==0.9.10 \
    termcolor tabulate yacs pycocotools omegaconf hydra-core regex ftfy submitit scikit-image shapely \
    portalocker antlr4-python3-runtime==4.9.3 cloudpickle h5py imageio tifffile networkx lazy-loader
  uv pip install --python "$EDEN_PY" --target "$runtime/san-python" wandb
  if ! compgen -G "$runtime/san-python/detectron2/_C*.so" >/dev/null; then
    (
      cd "$runtime/src/detectron2"
      export PYTHONPATH="$runtime/san-python:$runtime/python:$PYTHONPATH"
      MAX_JOBS=4 "$EDEN_PY" setup.py build_ext --build-lib "$runtime/san-python"
    )
  fi
  local target="$runtime/checkpoints/roam-san"
  local model=san_vit_b_16.pth
  local digest=d616d2767b206d66b70a7742398c9b818beaf9742e134894449196af11bf19da
  mkdir -p "$target"
  if [[ ! -f "$target/$model" ]]; then
    curl -fsSL --retry 3 --continue-at - \
      "https://huggingface.co/Mendel192/san/resolve/main/$model?download=true" -o "$target/$model.download"
    printf '%s  %s\n' "$digest" "$target/$model.download" | sha256sum --check
    mv "$target/$model.download" "$target/$model"
  fi
  printf '%s  %s\n' "$digest" "$target/$model" | sha256sum --check
}

if (( $# == 0 )); then
  printf 'Usage: %s socialnav|navharness|navgpt3|roam-san [...]\n' "$0" >&2
  exit 2
fi
for method in "$@"; do
  case "$method" in
    socialnav) install_socialnav ;;
    navharness) install_navharness ;;
    navgpt3) install_navgpt3 ;;
    roam-san) install_roam_san ;;
    *) printf 'Unknown method %s\n' "$method" >&2; exit 2 ;;
  esac
done
