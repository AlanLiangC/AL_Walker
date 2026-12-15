#!/usr/bin/env bash
# ==============================================================================
# CityNav v5 High-Efficiency Multi-GPU Full Benchmark Launcher (Track A / B / C)
# ==============================================================================
# Usage examples:
#   # 1. Evaluate a single Point-Goal / RGB-D / CoaP method on 8 GPUs (full 500-ep test split):
#   bash scripts/run_full_benchmark.sh --gpus 8 --method x-navdp
#   bash scripts/run_full_benchmark.sh --gpus 8 --method coap
#
#   # 2. Evaluate multiple methods in one sweep & auto-generate unified Markdown + LaTeX leaderboard:
#   bash scripts/run_full_benchmark.sh --gpus 8 --method "coap,flowpilot,citywalker,mbra,x-navdp"
#
#   # 3. Evaluate ANY local vLLM model as Agent-as-Policy (auto-launches multi-replica / TP vLLM + renderers):
#   bash scripts/run_full_benchmark.sh --gpus 8 --method vlm-agent \
#     --vlm-model /inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-72B-Instruct
#   bash scripts/run_full_benchmark.sh --gpus 8 --method vlm-skill-agent --vlm-model qwen3.6-35b
#   bash scripts/run_full_benchmark.sh --gpus 8 --method llm-agent --vlm-model deepseek-v4-flash
#
#   # 4. Dry-run to inspect exact GPU topology & resource allocation without launching:
#   bash scripts/run_full_benchmark.sh --gpus 8 --method vlm-agent --vlm-model qwen2.5-vl-72b --dry-run
#
#   # 5. Fast mini-run reusing already-running render(:8771) and vLLM(:8878) services:
#   bash scripts/run_full_benchmark.sh --gpus 2 --method "coap,vlm-agent" --split validation \
#     --limit 2 --render-urls http://127.0.0.1:8771 --vlm-urls http://127.0.0.1:8878/v1
# ==============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

GPUS=1
GPU_IDS=""
METHODS_RAW=""
SPLIT="test"
TRACK=""
ROBOT="go2"
TICKS=0
MAX_STEPS=6000
DEADLOCK_SECONDS=0
COAP_CONFIG=""
CLOCK_MODE="step-locked"
SHIELD=0
NO_EXACT_POSE=0
BACKEND="all"
IDS=""
LIMIT=0
CPU_WORKERS=0
RENDER_REPLICAS_PER_GPU=1
RENDER_PORT_BASE=18771
CARLA_PORT_BASE=24600
RENDER_QUEUE=0
RECORD_TRACE=0
PRESENTATION=""
VLM_MODEL=""
VLM_TP="auto"
VLM_MAX_LEN=8192
VLM_INTERVAL="0.8"
RENDER_URLS_EXT=""
VLM_URLS_EXT=""
OUT_DIR=""
DRY_RUN=0

usage() {
  cat << 'EOF'
Usage: bash scripts/run_full_benchmark.sh --gpus N --method METHOD[,METHOD2,...] [OPTIONS]

Required:
  --gpus N                 Number of GPUs to allocate (e.g. 1, 2, 4, 8, 16)
  --method LIST            Method name(s) or presets:
                             Single/CSV : coap, coap-headless, coap-rare-vlm,
                                          pure-pursuit, dwa, orca, mppi,
                                          flowpilot, citywalker, mbra, s2e-bc, x-navdp, socialnav,
                                          navgpt3-vla, gnm, vint, nomad,
                                          vlm-agent, vlm-skill-agent, llm-agent, vlm-waypoints, navharness
                             Presets    : all-classic | all-pointgoal | all-agent | all-imagegoal | all-core

Optional:
  --gpu-ids CSV            Explicit GPU IDs (default: 0,1,...,N-1)
  --split SPLIT            Dataset split: test (500, default) | validation (300) | train (2000)
  --track TRACK            Protocol track override: auto | track-a | track-b | track-c (default: per-method canonical)
  --robot ROBOT            go2 (default) | b2 | g1
  --clock-mode MODE        step-locked (default, fair quality) | realtime (latency-aware deployment)
  --shield                 Apply shared CoaP SafetyShield to external baselines
  --no-exact-pose          Use noisy urban-canyon GPS/IMU instead of RTK exact pose
  --backend TYPE           all (default) | native | synthetic
  --ids CSV                Explicit comma-separated episode IDs
  --limit N                Evaluate only first N episodes (great for quick checks)
  --max-steps N            Max steps per episode (default: 6000)
  --cpu-workers N          CPU worker count for headless methods (default: available CPU quota)
  --render-replicas-per-gpu N  Independent render servers per selected render GPU (default: 1)
  --render-port-base PORT  First HTTP port for this run's render servers (default: 18771)
  --carla-port-base PORT   First CARLA RPC port for this run (default: 24600)
  --presentation MODE      Require cinematic or standard lighting on rendered CoaP
  --render-queue           Share synthetic jobs with workers as they finish their CARLA groups
  --record-trace           Save each CoaP decision and sampled RGB frames
  --deadlock-seconds N     Same optional no-motion cutoff for all methods (default: 0)
  --coap-config FILE       Global YAML overrides for the CoaP methods in this run
  --vlm-model PATH|ALIAS   Local vLLM weight path or alias:
                             qwen2.5-vl-7b | qwen2.5-vl-32b | qwen2.5-vl-72b | qwen3.6-35b |
                             qwen3-vl-235b | gemma-3-27b | deepseek-v4-flash | qwen3-32b | glm-5
  --vlm-tp auto|1|2|4|8    Tensor parallelism per vLLM replica (default: auto from model size & GPU VRAM)
  --vlm-max-len N          vLLM max context length (default: 8192)
  --vlm-interval SEC       Agent query period in seconds (default: 0.8)
  --render-urls CSV        Reuse existing render endpoints (skips spawning new UE5/CARLA servers)
  --vlm-urls CSV           Reuse existing OpenAI-compatible vLLM endpoints (skips spawning vLLM)
  --output DIR             Output root directory (default: .eden/results/full_bench_<timestamp>)
  --dry-run                Print exact GPU topology & execution plan without launching
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpus) GPUS="$2"; shift 2 ;;
    --gpu-ids) GPU_IDS="$2"; shift 2 ;;
    --method|--methods) METHODS_RAW="$2"; shift 2 ;;
    --split) SPLIT="$2"; shift 2 ;;
    --track) TRACK="$2"; shift 2 ;;
    --robot) ROBOT="$2"; shift 2 ;;
    --ticks) TICKS="$2"; shift 2 ;;
    --max-steps) MAX_STEPS="$2"; shift 2 ;;
    --deadlock-seconds) DEADLOCK_SECONDS="$2"; shift 2 ;;
    --coap-config) COAP_CONFIG="$2"; shift 2 ;;
    --clock-mode) CLOCK_MODE="$2"; shift 2 ;;
    --shield) SHIELD=1; shift ;;
    --no-exact-pose) NO_EXACT_POSE=1; shift ;;
    --backend) BACKEND="$2"; shift 2 ;;
    --ids) IDS="$2"; shift 2 ;;
    --limit) LIMIT="$2"; shift 2 ;;
    --cpu-workers) CPU_WORKERS="$2"; shift 2 ;;
    --render-replicas-per-gpu) RENDER_REPLICAS_PER_GPU="$2"; shift 2 ;;
    --render-port-base) RENDER_PORT_BASE="$2"; shift 2 ;;
    --carla-port-base) CARLA_PORT_BASE="$2"; shift 2 ;;
    --render-queue) RENDER_QUEUE=1; shift ;;
    --record-trace) RECORD_TRACE=1; shift ;;
    --presentation) PRESENTATION="$2"; shift 2 ;;
    --vlm-model) VLM_MODEL="$2"; shift 2 ;;
    --vlm-tp) VLM_TP="$2"; shift 2 ;;
    --vlm-max-len) VLM_MAX_LEN="$2"; shift 2 ;;
    --vlm-interval) VLM_INTERVAL="$2"; shift 2 ;;
    --render-urls) RENDER_URLS_EXT="$2"; shift 2 ;;
    --vlm-urls) VLM_URLS_EXT="$2"; shift 2 ;;
    --output) OUT_DIR="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] Unknown argument: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ -z "$METHODS_RAW" ]]; then
  echo "[ERROR] --method is required." >&2
  usage
  exit 1
fi

if [[ ! "$RENDER_REPLICAS_PER_GPU" =~ ^[1-9][0-9]*$ ]]; then
  echo '[ERROR] --render-replicas-per-gpu must be a positive integer.' >&2
  exit 1
fi

for port_base in "$RENDER_PORT_BASE" "$CARLA_PORT_BASE"; do
  if [[ ! "$port_base" =~ ^[1-9][0-9]{0,4}$ ]] || (( port_base > 65535 )); then
    echo '[ERROR] Render and CARLA port bases must be TCP ports from 1 to 65535.' >&2
    exit 1
  fi
done

# Resolve preset groups
expand_methods() {
  local raw="$1"
  local out=()
  IFS=',' read -ra items <<< "$raw"
  for it in "${items[@]}"; do
    case "$it" in
      all-classic)    out+=(pure-pursuit dwa orca mppi) ;;
      all-pointgoal)  out+=(flowpilot citywalker mbra s2e-bc x-navdp socialnav) ;;
      all-agent)      out+=(vlm-agent vlm-skill-agent vlm-waypoints llm-agent navharness) ;;
      all-imagegoal)  out+=(gnm vint nomad) ;;
      all-core)       out+=(coap pure-pursuit dwa orca flowpilot citywalker mbra x-navdp socialnav vlm-agent vlm-skill-agent) ;;
      *)              out+=("$it") ;;
    esac
  done
  echo "${out[*]}"
}

read -ra METHODS <<< "$(expand_methods "$METHODS_RAW")"

# Resolve local vLLM model alias -> full path
resolve_vlm_model() {
  local m="$1"
  local pub="/inspire/hdd/global_public/public_models"
  case "${m,,}" in
    "")                     echo "$pub/Qwen/Qwen2.5-VL-7B-Instruct" ;;
    # --- Multimodal VLMs ---
    qwen3.5-0.8b)           echo "$pub/Qwen/Qwen3.5-0.8B" ;;
    qwen3.5-2b)             echo "$pub/Qwen/Qwen3.5-2B" ;;
    qwen2.5-vl-3b)          echo "$pub/Qwen/Qwen2.5-VL-3B-Instruct" ;;
    qwen3.5-4b)             echo "$pub/Qwen/Qwen3.5-4B" ;;
    qwen2.5-vl-7b)          echo "$pub/Qwen/Qwen2.5-VL-7B-Instruct" ;;
    qwen3.5-9b)             echo "$pub/Qwen/Qwen3.5-9B" ;;
    qwen3.5-27b)            echo "$pub/Qwen/Qwen3.5-27B" ;;
    qwen3.8-27b)            echo "$pub/Qwen/Qwen3.8-27B" ;;
    qwen2.5-vl-32b)         echo "$pub/Qwen/Qwen2.5-VL-32B-Instruct" ;;
    qwen3.6-35b|qwen3.6-35b-fp8) echo "$pub/Qwen/Qwen-3.6-35B-A3B-FP8" ;;
    qwen3.6-35b-bf16)       echo "$pub/Qwen/Qwen3.6-35B-A3B" ;;
    qwen3.5-122b-fp8)       echo "$pub/Qwen/Qwen3.5-122B-A10B-FP8" ;;
    qwen2.5-vl-72b)         echo "$pub/Qwen/Qwen2.5-VL-72B-Instruct" ;;
    qwen3-vl-235b)          echo "$pub/Qwen/Qwen3-VL-235B-A22B-Instruct-FP8" ;;
    gemma-3-27b)            echo "$pub/google/gemma-3-27b-it" ;;
    gemma-4-31b)            echo "$pub/google/gemma-4-31B" ;;
    # --- Pure-Text LLMs & Reasoning Models ---
    qwen2.5-0.5b)           echo "$pub/Qwen/Qwen2.5-0.5B-Instruct" ;;
    qwen2.5-3b)             echo "$pub/Qwen/Qwen2.5-3B-Instruct" ;;
    qwen2.5-7b)             echo "$pub/Qwen/Qwen2.5-7B-Instruct" ;;
    qwen2.5-coder-7b)       echo "$pub/Qwen/Qwen2.5-Coder-7B-Instruct" ;;
    qwen2.5-14b)            echo "$pub/Qwen/Qwen2.5-14B-Instruct" ;;
    qwen2.5-32b)            echo "$pub/Qwen/Qwen2.5-32B-Instruct" ;;
    qwen2.5-72b)            echo "$pub/Qwen/Qwen2.5-72B-Instruct" ;;
    llama-3.1-8b)           echo "$pub/meta-llama/Llama-3.1-8B-Instruct" ;;
    llama-3.1-70b)          echo "$pub/meta-llama/Llama-3.1-70B-Instruct" ;;
    llama-3.3-70b)          echo "$pub/meta-llama/Llama-3.3-70B-Instruct" ;;
    qwen3-8b)               echo "$pub/Qwen/Qwen3-8B" ;;
    qwen3-14b)              echo "$pub/Qwen/Qwen3-14B" ;;
    qwen3-30b-a3b)          echo "$pub/Qwen/Qwen3-30B-A3B-Instruct-2507" ;;
    qwen3-32b)              echo "$pub/Qwen/Qwen3-32B" ;;
    qwen3-next-80b)         echo "$pub/Qwen/Qwen3-Next-80B-A3B-Instruct" ;;
    qwen3-235b-fp8)         echo "$pub/Qwen/Qwen3-235B-A22B-Instruct-2507-FP8" ;;
    deepseek-r1-32b)        echo "$pub/deepseek-ai/DeepSeek-R1-Distill-Qwen-32B" ;;
    deepseek-r1-70b)        echo "$pub/deepseek-ai/DeepSeek-R1-Distill-Llama-70B" ;;
    deepseek-r1)            echo "$pub/deepseek-ai/DeepSeek-R1" ;;
    deepseek-v4-flash)      echo "$pub/deepseek-ai/DeepSeek-V4-Flash-FP8" ;;
    deepseek-v4-pro)        echo "$pub/deepseek-ai/DeepSeek-V4-Pro-FP8" ;;
    glm-4-32b)              echo "$pub/zai-org/GLM-4-32B-0414" ;;
    glm-4.5-air|glm-4.5-air-fp8) echo "$pub/zai-org/GLM-4.5-Air-FP8" ;;
    glm-5)                  echo "$pub/zai-org/GLM-5-FP8" ;;
    minimax-m2.5)           echo "$pub/MiniMaxAI/MiniMax-M2.5" ;;
    kimi-k2.5)              echo "$pub/moonshotai/Kimi-K2.5" ;;
    *)                      echo "$m" ;;
  esac
}

VLM_MODEL_PATH="$(resolve_vlm_model "$VLM_MODEL")"
VLM_SERVED_NAME="$(basename "$VLM_MODEL_PATH")"

# Build GPU ID list
GPU_ARR=()
if [[ -n "$GPU_IDS" ]]; then
  IFS=',' read -ra GPU_ARR <<< "$GPU_IDS"
  GPUS="${#GPU_ARR[@]}"
else
  for ((i=0; i<GPUS; i++)); do GPU_ARR+=("$i"); done
fi

# Detect per-GPU VRAM (MiB) for smart co-location & TP sizing
GPU_VRAM_MIB=49140
if command -v nvidia-smi >/dev/null 2>&1; then
  vram_q=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -n 1 || true)
  [[ "$vram_q" =~ ^[0-9]+$ ]] && GPU_VRAM_MIB="$vram_q"
fi

# Infer Tensor Parallelism if --vlm-tp auto (uses actual on-disk safetensors weight size!)
infer_tp() {
  local path="$1"
  local vram="$2"
  local max_g="$3"
  local tp=1
  if [[ "$VLM_TP" != "auto" ]]; then
    echo "$VLM_TP"; return
  fi
  if [[ -d "$path" ]]; then
    local weight_mib
    weight_mib="$(python3 -c '
import glob, os, sys
b = sum(os.path.getsize(f) for f in glob.glob(os.path.join(sys.argv[1], "*.safetensors")))
print(int(b // (1024 * 1024)))
' "$path" 2>/dev/null || echo 0)"
    if [[ "$weight_mib" =~ ^[0-9]+$ ]] && (( weight_mib > 0 )); then
      # Keep >=20% VRAM headroom for KV cache + CUDA graphs + activations (usable ~80% per GPU)
      local usable_per_gpu=$(( vram * 80 / 100 ))
      for cand in 1 2 4 8; do
        if (( cand * usable_per_gpu >= weight_mib )); then
          tp="$cand"
          break
        fi
        tp="$cand"
      done
      (( tp > max_g )) && tp="$max_g"
      echo "$tp"; return
    fi
  fi
  local low="${path,,}"
  if [[ "$low" =~ 235b|397b|671b|m2\.5 ]]; then
    tp=$(( vram >= 75000 ? 4 : 8 ))
  elif [[ "$low" =~ 122b|80b|72b|70b|4\.5-air ]]; then
    tp=$(( vram >= 75000 ? 2 : 4 ))
  elif [[ "$low" =~ 32b|35b|31b|27b|30b ]]; then
    if [[ "$low" =~ fp8|w8a8 ]]; then
      tp=1
    else
      tp=$(( vram >= 75000 ? 1 : 2 ))
    fi
  else
    tp=1
  fi
  (( tp > max_g )) && tp="$max_g"
  echo "$tp"
}

TS="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="${OUT_DIR:-$ROOT/.eden/results/full_bench_${TS}}"
LOG_DIR="$OUT_DIR/_logs"
if (( ! DRY_RUN )); then
  mkdir -p "$OUT_DIR" "$LOG_DIR"
  exec {RUN_LOCK_FD}>"$OUT_DIR/.benchmark.lock"
  if ! flock -n "$RUN_LOCK_FD"; then
    echo "[ERROR] A benchmark already owns the output directory $OUT_DIR." >&2
    exit 1
  fi
fi

source "$ROOT/tools/eden/env.sh"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1 HF_HUB_OFFLINE=1
export NO_PROXY="127.0.0.1,localhost,::1${NO_PROXY:+,$NO_PROXY}"
export no_proxy="127.0.0.1,localhost,::1${no_proxy:+,$no_proxy}"
NPROC="$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc 2>/dev/null || echo 16)"
if [[ -r /sys/fs/cgroup/cpu.max ]]; then
  read -r quota period < /sys/fs/cgroup/cpu.max
  if [[ "$quota" =~ ^[0-9]+$ && "$period" =~ ^[1-9][0-9]*$ ]]; then
    budget=$(( (quota + period - 1) / period ))
    (( budget < NPROC )) && NPROC="$budget"
  fi
fi
if (( CPU_WORKERS <= 0 )); then
  CPU_WORKERS="$NPROC"
fi

SPAWNED_PIDS=()
cleanup() {
  if (( ${#SPAWNED_PIDS[@]} > 0 )); then
    echo "[bench] Cleaning up ${#SPAWNED_PIDS[@]} temporary render/vLLM server processes..."
    for pid in "${SPAWNED_PIDS[@]}"; do
      kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

wait_http_ok() {
  local url="$1"
  local name="$2"
  local timeout_s="$3"
  local pid="${4:-}"
  local logf="${5:-}"
  local t=0
  while (( t < timeout_s )); do
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
      echo "  [ERROR] $name process (PID=$pid) exited early! Log tail ($logf):" >&2
      [[ -f "$logf" ]] && tail -n 25 "$logf" >&2
      return 1
    fi
    local code
    code="$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 2 "$url" 2>/dev/null || echo 000)"
    if [[ "$code" =~ ^[0-9]+$ ]] && (( code >= 200 && code < 400 )); then
      echo "  [OK] $name ready at $url (HTTP $code, ${t}s)"
      return 0
    fi
    sleep 2
    t=$((t + 2))
  done
  echo "  [ERROR] Timed out waiting for $name at $url after ${timeout_s}s" >&2
  [[ -n "$logf" && -f "$logf" ]] && { echo "  --- Log tail ($logf) ---" >&2; tail -n 25 "$logf" >&2; }
  return 1
}

start_render_servers() {
  local -n _gpus_ref=$1
  local render_devices=()
  local gpu replica
  for ((replica=0; replica<RENDER_REPLICAS_PER_GPU; replica++)); do
    for gpu in "${_gpus_ref[@]}"; do render_devices+=("$gpu"); done
  done
  if (( RENDER_PORT_BASE + ${#render_devices[@]} - 1 > 65535 ||
        CARLA_PORT_BASE + (${#render_devices[@]} - 1) * 10 + 2 > 65535 )); then
    echo '[ERROR] The replica count exceeds the available port range.' >&2
    return 1
  fi
  if (( ! DRY_RUN )); then
    local render_port
    for ((render_port=RENDER_PORT_BASE; render_port<RENDER_PORT_BASE+${#render_devices[@]}; render_port++)); do
      if ( : >"/dev/tcp/127.0.0.1/$render_port" ) 2>/dev/null; then
        echo "[ERROR] Render port $render_port is already in use. Set --render-port-base or pass an existing service with --render-urls." >&2
        return 1
      fi
    done
  fi
  RENDER_URLS_LIST=()
  # Keep policy workers single-threaded. Split the CPU budget across render
  # replicas so the RGB lighting pass can run its short OpenMP loops in parallel.
  local render_threads=$(( (NPROC + ${#render_devices[@]} - 1) / ${#render_devices[@]} ))
  if (( render_threads > 12 )); then render_threads=12; fi
  local _pids=()
  local _logs=()
  for idx in "${!render_devices[@]}"; do
    local g="${render_devices[$idx]}"
    local port=$((RENDER_PORT_BASE + idx))
    local carla_port=$((CARLA_PORT_BASE + idx * 10))
    local ue_inst="bench_r${idx}_gpu${g}_p${port}"
    local logf="$LOG_DIR/render_gpu${g}_p${port}.log"
    echo "  [spawn] Render Server GPU=$g port=$port carla_port=$carla_port -> $logf"
    if (( ! DRY_RUN )); then
      setsid env CITYNAV_CARLA_PORT="$carla_port" CITYNAV_UE_INSTANCE="$ue_inst" \
        OMP_NUM_THREADS="$render_threads" OMP_WAIT_POLICY=PASSIVE \
        bash "$ROOT/tools/visual/run.sh" --native --photo-gpu "$g" --port "$port" >"$logf" 2>&1 &
      local pid="$!"
      SPAWNED_PIDS+=("$pid")
      _pids+=("$pid")
      _logs+=("$logf")
    fi
    RENDER_URLS_LIST+=("http://127.0.0.1:${port}")
  done
  if (( ! DRY_RUN )); then
    for idx in "${!RENDER_URLS_LIST[@]}"; do
      wait_http_ok "${RENDER_URLS_LIST[$idx]}/eden/health" "Render[$idx]" 180 "${_pids[$idx]}" "${_logs[$idx]}"
    done
  fi
}

start_vllm_servers() {
  local -n _vgpus_ref=$1
  local tp="$2"
  local base_port=18878
  VLM_URLS_LIST=()
  local _pids=()
  local _logs=()
  local n_g="${#_vgpus_ref[@]}"
  local n_rep=$(( n_g / tp ))
  (( n_rep < 1 )) && n_rep=1
  for ((r=0; r<n_rep; r++)); do
    local slice=("${_vgpus_ref[@]:$((r*tp)):$tp}")
    local g_csv
    g_csv="$(IFS=,; echo "${slice[*]}")"
    local port=$((base_port + r))
    local logf="$LOG_DIR/vllm_r${r}_gpu${g_csv//,/-}_p${port}.log"
    echo "  [spawn] vLLM Replica #$r model=$VLM_SERVED_NAME TP=$tp GPUs=$g_csv port=$port -> $logf"
    if (( ! DRY_RUN )); then
      setsid env -u PYTHONPATH bash "$ROOT/scripts/serve_vllm.sh" \
        --gpu "$g_csv" --tp "$tp" --port "$port" \
        --model "$VLM_MODEL_PATH" --name "$VLM_SERVED_NAME" \
        --max-len "$VLM_MAX_LEN" --gpu-util 0.86 >"$logf" 2>&1 &
      local pid="$!"
      SPAWNED_PIDS+=("$pid")
      _pids+=("$pid")
      _logs+=("$logf")
    fi
    VLM_URLS_LIST+=("http://127.0.0.1:${port}/v1")
  done
  if (( ! DRY_RUN )); then
    for idx in "${!VLM_URLS_LIST[@]}"; do
      wait_http_ok "${VLM_URLS_LIST[$idx]}/models" "vLLM[$idx]" 600 "${_pids[$idx]}" "${_logs[$idx]}"
    done
  fi
}

# Classify methods requested
NEED_RENDER=0
NEED_VLM=0
for m in "${METHODS[@]}"; do
  case "$m" in
    pure-pursuit|dwa|orca|mppi|coap-headless) ;;
    llm-agent) NEED_VLM=1 ;;
    vlm-agent|vlm-skill-agent|vlm-waypoints|navharness|coap-rare-vlm) NEED_RENDER=1; NEED_VLM=1 ;;
    *) NEED_RENDER=1 ;;
  esac
done

echo "=============================================================================="
echo " CityNav v5 Multi-GPU Full Benchmark Launcher"
echo "=============================================================================="
echo "  GPUs        : $GPUS (${GPU_ARR[*]}) | VRAM=${GPU_VRAM_MIB} MiB/GPU | CPUs=$NPROC"
echo "  Methods     : ${METHODS[*]}"
echo "  Split/Track : split=$SPLIT | track=${TRACK:-<per-method-canonical>} | clock=$CLOCK_MODE"
echo "  Output Dir  : $OUT_DIR"
(( NEED_VLM )) && echo "  vLLM Weight : $VLM_MODEL_PATH (served=$VLM_SERVED_NAME)"
echo "=============================================================================="

# Plan optimal GPU topology across all requested GPUs!
RENDER_GPUS=()
POLICY_GPUS=()
VLM_GPUS=()

if [[ -n "$RENDER_URLS_EXT" ]]; then
  IFS=',' read -ra RENDER_URLS_LIST <<< "$RENDER_URLS_EXT"
else
  RENDER_URLS_LIST=()
fi
if [[ -n "$VLM_URLS_EXT" ]]; then
  IFS=',' read -ra VLM_URLS_LIST <<< "$VLM_URLS_EXT"
else
  VLM_URLS_LIST=()
fi

if (( NEED_VLM && ${#VLM_URLS_LIST[@]} == 0 )); then
  # Partition GPUs between Render & vLLM replicas
  if (( NEED_RENDER && ${#RENDER_URLS_LIST[@]} == 0 )); then
    if (( GPUS == 1 )); then
      RENDER_GPUS=("${GPU_ARR[0]}")
      VLM_GPUS=("${GPU_ARR[0]}")
    else
      # Maximize GPU utilization with ZERO idle GPUs & ZERO CARLA map ping-pong:
      # Small TP=1 VLMs (<=22GB) saturate 3+ Render streams per vLLM GPU via continuous batching -> 6R + 2V on 8 GPUs!
      # Larger TP=1 FP8 (35GB) -> 5R + 3V on 8 GPUs; TP=2 -> 4R + 2xTP2; TP=4 -> 4R + 1xTP4.
      tp_est="$(infer_tp "$VLM_MODEL_PATH" "$GPU_VRAM_MIB" $((GPUS - 1)))"
      low_m="${VLM_MODEL_PATH,,}"
      if (( tp_est == 1 && GPUS >= 6 )); then
        if [[ "$low_m" =~ 35b|32b|30b|27b ]]; then
          n_vrep=$(( GPUS >= 8 ? 3 : 2 ))
        else
          n_vrep=2
        fi
        n_vllm_g="$n_vrep"
        n_rend=$(( GPUS - n_vllm_g ))
      else
        target_vllm_g=$(( GPUS / 2 ))
        n_vrep=$(( target_vllm_g / tp_est ))
        (( n_vrep < 1 )) && n_vrep=1
        n_vllm_g=$(( n_vrep * tp_est ))
        n_rend=$(( GPUS - n_vllm_g ))
      fi
      if (( n_rend < 1 )); then
        n_rend=1
        n_vllm_g=$(( GPUS - 1 ))
      fi
      RENDER_GPUS=("${GPU_ARR[@]:0:$n_rend}")
      VLM_GPUS=("${GPU_ARR[@]:$n_rend}")
    fi
  else
    VLM_GPUS=("${GPU_ARR[@]}")
  fi
  VLM_TP_ACTUAL="$(infer_tp "$VLM_MODEL_PATH" "$GPU_VRAM_MIB" "${#VLM_GPUS[@]}")"
  echo "[plan] vLLM GPUs=(${VLM_GPUS[*]}) TP=$VLM_TP_ACTUAL | Render GPUs=(${RENDER_GPUS[*]:-external})"
  (( ${#RENDER_GPUS[@]} > 0 )) && start_render_servers RENDER_GPUS
  start_vllm_servers VLM_GPUS "$VLM_TP_ACTUAL"
elif (( NEED_RENDER && ${#RENDER_URLS_LIST[@]} == 0 )); then
  # Pure rendered neural/CoaP sweep: co-locate Render+Policy on every >=32GB GPU for N-way linear scaling!
  if (( GPU_VRAM_MIB >= 32000 || GPUS == 1 )); then
    RENDER_GPUS=("${GPU_ARR[@]}")
    POLICY_GPUS=("${GPU_ARR[@]}")
  else
    half=$(( GPUS / 2 ))
    RENDER_GPUS=("${GPU_ARR[@]:0:$half}")
    POLICY_GPUS=("${GPU_ARR[@]:$half}")
  fi
  echo "[plan] Rendered Neural Topology: ${#RENDER_GPUS[@]} Render GPUs (${RENDER_GPUS[*]}) + ${#POLICY_GPUS[@]} Policy GPUs (${POLICY_GPUS[*]})"
  start_render_servers RENDER_GPUS
fi

if (( ${#POLICY_GPUS[@]} == 0 )); then
  # Choose free GPUs for policy workers when external render/vllm URLs were passed
  POLICY_GPUS=("${GPU_ARR[@]}")
fi

# Build comma-separated endpoint & device strings
RENDER_CSV="$(IFS=,; echo "${RENDER_URLS_LIST[*]:-}")"
VLM_CSV="$(IFS=,; echo "${VLM_URLS_LIST[*]:-}")"
DEV_LIST=()
for g in "${POLICY_GPUS[@]}"; do DEV_LIST+=("cuda:${g}"); done
DEV_CSV="$(IFS=,; echo "${DEV_LIST[*]}")"

# Execute each requested method cleanly with optimal worker count & Python path
for method in "${METHODS[@]}"; do
  echo ""
  echo "------------------------------------------------------------------------------"
  echo " Running Method: $method (split=$SPLIT)"
  echo "------------------------------------------------------------------------------"
  M_OUT="$OUT_DIR/$method"
  M_WORKERS=1
  M_DEVS="$DEV_CSV"
  M_REND="$RENDER_CSV"
  M_PYPATH="$CITYNAV_EDEN_ROOT/baselines/python:$CITYNAV_EDEN_ROOT/social/python:${PYTHONPATH:-}:$ROOT"

  case "$method" in
    pure-pursuit|dwa|orca|mppi|coap-headless)
      M_WORKERS="$CPU_WORKERS"
      M_DEVS="cpu"
      M_REND=""
      ;;
    llm-agent)
      # Headless text-only agent: saturate vLLM continuous batching (16..64 concurrent CPU workers)!
      n_vrep=$(( ${#VLM_URLS_LIST[@]} > 0 ? ${#VLM_URLS_LIST[@]} : 1 ))
      M_WORKERS=$(( n_vrep * 8 ))
      (( M_WORKERS < 16 )) && M_WORKERS=16
      (( M_WORKERS > CPU_WORKERS )) && M_WORKERS="$CPU_WORKERS"
      M_DEVS="cpu"
      M_REND=""
      ;;
    vlm-agent|vlm-skill-agent|vlm-waypoints|navharness)
      # 1 dedicated worker per Render server -> ZERO cross-shard CARLA map reload ping-pong;
      # multiple Render workers share vLLM replicas cleanly via continuous batching.
      M_WORKERS="${#RENDER_URLS_LIST[@]}"
      (( M_WORKERS < 1 )) && M_WORKERS=1
      ;;
    navgpt3-vla)
      M_PYPATH="$CITYNAV_EDEN_ROOT/baselines/navgpt3-python:$M_PYPATH"
      M_WORKERS="${#RENDER_URLS_LIST[@]}"
      (( M_WORKERS < 1 )) && M_WORKERS=1
      ;;
    *)
      M_WORKERS="${#RENDER_URLS_LIST[@]}"
      (( M_WORKERS < 1 )) && M_WORKERS=1
      ;;
  esac

  CMD=(
    "$EDEN_PY" "$ROOT/scripts/benchmark_orchestrator.py"
    --method "$method"
    --split "$SPLIT"
    --robot "$ROBOT"
    --max-steps "$MAX_STEPS"
    --deadlock-seconds "$DEADLOCK_SECONDS"
    --clock-mode "$CLOCK_MODE"
    --backend "$BACKEND"
    --workers "$M_WORKERS"
    --devices "$M_DEVS"
    --vlm-model "$( (( ${#VLM_URLS_LIST[@]} > 0 )) && echo "auto" || echo "$VLM_SERVED_NAME" )"
    --vlm-interval "$VLM_INTERVAL"
    --output "$M_OUT"
  )
  [[ -n "$TRACK" ]] && CMD+=(--track "$TRACK")
  if [[ -n "$COAP_CONFIG" && ( "$method" == coap || "$method" == coap-headless || "$method" == coap-rare-vlm ) ]]; then
    CMD+=(--coap-config "$COAP_CONFIG")
  fi
  if [[ -n "$PRESENTATION" && ( "$method" == coap || "$method" == coap-rare-vlm ) ]]; then
    CMD+=(--presentation "$PRESENTATION")
  fi
  if (( RENDER_QUEUE )) && [[ "$method" == coap || "$method" == coap-rare-vlm ]]; then
    CMD+=(--render-queue)
  fi
  if (( RECORD_TRACE )) && [[ "$method" == coap || "$method" == coap-headless || "$method" == coap-rare-vlm ]]; then
    CMD+=(--record-trace)
  fi
  (( TICKS > 0 )) && CMD+=(--ticks "$TICKS")
  (( SHIELD )) && CMD+=(--shield)
  (( NO_EXACT_POSE )) && CMD+=(--no-exact-pose)
  [[ -n "$IDS" ]] && CMD+=(--ids "$IDS")
  (( LIMIT > 0 )) && CMD+=(--limit "$LIMIT")
  [[ -n "$M_REND" ]] && CMD+=(--render-urls "$M_REND")
  [[ -n "$VLM_CSV" ]] && CMD+=(--vlm-urls "$VLM_CSV")

  echo "  [workers=$M_WORKERS] ${CMD[*]}"
  if (( ! DRY_RUN )); then
    PYTHONPATH="$M_PYPATH" "${CMD[@]}"
  fi
done

if (( DRY_RUN )); then
  echo ""
  echo "[DRY-RUN COMPLETE] No processes were launched. Remove --dry-run to execute."
  exit 0
fi

# Final cross-method unified benchmark aggregation (JSON + Markdown + LaTeX)
echo ""
echo "=============================================================================="
echo " Generating Unified Multi-Method CityNav v5 Leaderboard -> $OUT_DIR/report"
echo "=============================================================================="
PYTHONPATH="$CITYNAV_EDEN_ROOT/social/python:${PYTHONPATH:-}:$ROOT" "$EDEN_PY" \
  -m nav_cap.eval.benchmark_metrics \
  --inputs "$OUT_DIR" \
  --out-dir "$OUT_DIR/report" \
  --title "CityNav v5 Benchmark Leaderboard ($SPLIT · ${METHODS[*]})"
