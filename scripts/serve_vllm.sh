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

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpu) GPU="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --model) MODEL_PATH="$2"; shift 2 ;;
    --name) SERVED_NAME="$2"; shift 2 ;;
    --max-len) MAX_LEN="$2"; shift 2 ;;
    --gpu-util) GPU_UTIL="$2"; shift 2 ;;
    --tp) TP="$2"; shift 2 ;;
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
echo "[vLLM] Starting $SERVED_NAME from $MODEL_PATH on GPU=$GPU port=$PORT backend=$ATTN_BACKEND"
export CUDA_VISIBLE_DEVICES="$GPU"
export PYTHONPATH="$SCRIPT_DIR/_vllm_compat:${PYTHONPATH:-}"
exec /usr/local/bin/vllm serve "$MODEL_PATH" \
  --served-model-name "$SERVED_NAME" \
  --tensor-parallel-size "$TP" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --gpu-memory-utilization "$GPU_UTIL" \
  --max-model-len "$MAX_LEN" \
  --attention-backend "$ATTN_BACKEND" \
  --mm-encoder-attn-backend TORCH_SDPA \
  --enforce-eager \
  --trust-remote-code
