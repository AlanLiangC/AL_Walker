#!/usr/bin/env bash
set -euo pipefail

GPU="${VLLM_GPU:-3}"
PORT="${VLLM_PORT:-8000}"
MODEL_PATH="${VLLM_MODEL_PATH:-/inspire/hdd/global_public/public_models/Qwen/Qwen-3.6-35B-A3B-FP8}"
SERVED_NAME="${VLLM_SERVED_NAME:-coap-architect}"
MAX_LEN="${VLLM_MAX_MODEL_LEN:-12288}"
GPU_UTIL="${VLLM_GPU_UTIL:-0.88}"
ATTN_BACKEND="${VLLM_ATTENTION_BACKEND:-TRITON_ATTN}"
TP="${VLLM_TP:-1}"
ENFORCE_EAGER="${VLLM_ENFORCE_EAGER:-0}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpu) GPU="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --model) MODEL_PATH="$2"; shift 2 ;;
    --name) SERVED_NAME="$2"; shift 2 ;;
    --max-len) MAX_LEN="$2"; shift 2 ;;
    --gpu-util) GPU_UTIL="$2"; shift 2 ;;
    --tp) TP="$2"; shift 2 ;;
    --eager) ENFORCE_EAGER=1; shift ;;
    --fast-9b)
      MODEL_PATH="/inspire/hdd/global_public/public_models/Qwen/Qwen3.5-9B"
      SERVED_NAME="coap-architect"
      MAX_LEN="12288"
      GPU_UTIL="0.65"
      shift
      ;;
    --fast-7b)
      MODEL_PATH="/inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-7B-Instruct"
      SERVED_NAME="coap-architect"
      MAX_LEN="8192"
      GPU_UTIL="0.55"
      shift
      ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
echo "[vLLM] Starting $SERVED_NAME from $MODEL_PATH on GPU=$GPU TP=$TP port=$PORT backend=$ATTN_BACKEND"
# Strictly isolate system /usr/local/bin/vllm (system PyTorch ABI & short /tmp ZMQ IPC path)
# from .eden/site-packages PYTHONPATH and long .eden/tmp TMPDIR (>107 char AF_UNIX limit).
unset PYTHONHOME PYTHONUSERBASE MASTER_PORT VLLM_PORT VLLM_HOST_IP
export TMPDIR="/tmp" TEMP="/tmp" TMP="/tmp"
export CUDA_VISIBLE_DEVICES="$GPU"
export PYTHONPATH="$SCRIPT_DIR/_vllm_compat"
export VLLM_WORKER_MULTIPROC_METHOD="${VLLM_WORKER_MULTIPROC_METHOD:-spawn}"
EXTRA_ARGS=(--enable-prefix-caching)
if [[ "$ENFORCE_EAGER" == "1" ]]; then
  EXTRA_ARGS+=(--enforce-eager)
fi
# Only pass multimodal vision-encoder flag for VLM checkpoints that actually have vision_config
if [[ -f "$MODEL_PATH/config.json" ]] && grep -q '"vision_config"' "$MODEL_PATH/config.json" 2>/dev/null; then
  EXTRA_ARGS+=(--mm-encoder-attn-backend TORCH_SDPA)
fi
exec /usr/local/bin/vllm serve "$MODEL_PATH" \
  --served-model-name "$SERVED_NAME" \
  --tensor-parallel-size "$TP" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --gpu-memory-utilization "$GPU_UTIL" \
  --max-model-len "$MAX_LEN" \
  --attention-backend "$ATTN_BACKEND" \
  --trust-remote-code \
  "${EXTRA_ARGS[@]}"
