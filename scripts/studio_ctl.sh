#!/usr/bin/env bash
# Unified lifecycle manager for AL_Walker CoaP Studio stack:
#   1. render : UE5 + CARLA native renderer      (default GPU 0, port 8771)
#   2. vllm   : Shared Qwen2.5-VL-7B vLLM server (default GPU 1, port 8878, name gpt-roam-qwen)
#   3. web    : CoaP Web Testing Studio          (default port 8790, baselines on cuda:2, GDINO on GPU 3)
#
# Usage:
#   bash scripts/studio_ctl.sh start   [all|render|vllm|web] [--no-vllm]
#   bash scripts/studio_ctl.sh stop    [all|render|vllm|web]    (alias: kill)
#   bash scripts/studio_ctl.sh restart [all|render|vllm|web] [--no-vllm]
#   bash scripts/studio_ctl.sh status
#   bash scripts/studio_ctl.sh logs    [render|vllm|web|all] [N]

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

RUN_DIR="${STUDIO_RUN_DIR:-$ROOT_DIR/.eden/run/studio}"
LOG_DIR="$RUN_DIR/logs"
mkdir -p "$RUN_DIR" "$LOG_DIR"

# Configurable ports & GPUs (override via environment variables)
RENDER_PORT="${COAP_RENDER_PORT:-8771}"
RENDER_GPU="${COAP_RENDER_GPU:-0}"
VLLM_PORT="${COAP_VLLM_PORT:-8878}"
VLLM_GPU="${COAP_VLLM_GPU:-1}"
VLLM_MODEL="${COAP_VLLM_MODEL:-gpt-roam-qwen}"
VLLM_MODEL_PATH="${COAP_VLLM_MODEL_PATH:-/inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-7B-Instruct}"
VLLM_MAX_LEN="${COAP_VLLM_MAX_LEN:-8192}"
VLLM_GPU_UTIL="${COAP_VLLM_GPU_UTIL:-0.45}"
WEB_HOST="${COAP_WEB_HOST:-0.0.0.0}"
WEB_PORT="${COAP_WEB_PORT:-8790}"
BASELINE_DEVICE="${COAP_BASELINE_DEVICE:-cuda:2}"
VISION_GPU="${COAP_VISION_GPU:-3}"
WAIT_RENDER_S="${STUDIO_WAIT_RENDER_S:-120}"
WAIT_VLLM_S="${STUDIO_WAIT_VLLM_S:-180}"
WAIT_WEB_S="${STUDIO_WAIT_WEB_S:-45}"

# Colors when interactive
if [[ -t 1 ]]; then
  C_GRN='\033[0;32m'; C_YLW='\033[0;33m'; C_RED='\033[0;31m'; C_CYN='\033[0;36m'; C_RST='\033[0m'
else
  C_GRN=''; C_YLW=''; C_RED=''; C_CYN=''; C_RST=''
fi

info()  { printf "${C_CYN}[studio]${C_RST} %s\n" "$*"; }
ok()    { printf "${C_GRN}[  OK  ]${C_RST} %s\n" "$*"; }
warn()  { printf "${C_YLW}[ WARN ]${C_RST} %s\n" "$*"; }
err()   { printf "${C_RED}[ FAIL ]${C_RST} %s\n" "$*" >&2; }

pid_file() { echo "$RUN_DIR/$1.pid"; }
log_file() { echo "$LOG_DIR/$1.log"; }

port_pids() {
  local port="$1"
  ss -tlnp 2>/dev/null \
    | awk -v p=":$port" '$4 ~ (p "$") {print $0}' \
    | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true
}

http_probe() {
  local url="$1"
  local max_code="${2:-399}"
  local code
  code="$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 2 "$url" 2>/dev/null || echo 000)"
  [[ "$code" =~ ^[0-9]+$ ]] && (( code >= 200 && code <= max_code ))
}

service_port() {
  case "$1" in
    render) echo "$RENDER_PORT" ;;
    vllm)   echo "$VLLM_PORT" ;;
    web)    echo "$WEB_PORT" ;;
  esac
}

service_health() {
  case "$1" in
    render) http_probe "http://127.0.0.1:${RENDER_PORT}/" 499 ;;
    vllm)   http_probe "http://127.0.0.1:${VLLM_PORT}/v1/models" 299 ;;
    web)    http_probe "http://127.0.0.1:${WEB_PORT}/api/status" 299 ;;
  esac
}

service_pid() {
  local svc="$1" pf p
  pf="$(pid_file "$svc")"
  if [[ -f "$pf" ]]; then
    p="$(cat "$pf" 2>/dev/null || true)"
    if [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null; then
      echo "$p"
      return 0
    fi
  fi
  p="$(port_pids "$(service_port "$svc")" | head -n 1 || true)"
  [[ -n "$p" ]] && echo "$p" || true
}

kill_tree() {
  local pid="$1" sig="${2:-TERM}" children
  [[ -z "$pid" ]] && return 0
  children="$(pgrep -P "$pid" 2>/dev/null || true)"
  for c in $children; do
    kill_tree "$c" "$sig"
  done
  kill "-$sig" "$pid" 2>/dev/null || true
}

wait_dead() {
  local svc="$1" timeout="${2:-10}" port i pids
  port="$(service_port "$svc")"
  for ((i=0; i<timeout*2; i++)); do
    pids="$(port_pids "$port")"
    local pf p=""
    pf="$(pid_file "$svc")"
    [[ -f "$pf" ]] && p="$(cat "$pf" 2>/dev/null || true)"
    if [[ -z "$pids" ]] && { [[ -z "$p" ]] || ! kill -0 "$p" 2>/dev/null; }; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}

stop_service() {
  local svc="$1" port pf p lpids any=0
  port="$(service_port "$svc")"
  pf="$(pid_file "$svc")"
  p=""
  [[ -f "$pf" ]] && p="$(cat "$pf" 2>/dev/null || true)"
  lpids="$(port_pids "$port")"

  if [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null; then
    any=1
    info "停止 $svc (pid=$p, port=$port)..."
    kill_tree "$p" TERM
    kill -TERM "-$p" 2>/dev/null || true
  fi
  for lp in $lpids; do
    any=1
    info "停止 $svc 监听进程 (pid=$lp, port=$port)..."
    kill_tree "$lp" TERM
  done

  # Clean up detached helper workers belonging to this service
  if [[ "$svc" == "render" ]]; then
    for extra in $(pgrep -f "native-city-worker\.py|CarlaUnreal-Linux-Shipping|services\.eden\.server.*--port $port" 2>/dev/null || true); do
      any=1; kill -TERM "$extra" 2>/dev/null || true
    done
  elif [[ "$svc" == "web" ]]; then
    for extra in $(pgrep -f "nav_cap\.web\.baseline_worker|nav_cap/web/server\.py.*--port $port|open_vocab_vision" 2>/dev/null || true); do
      any=1; kill -TERM "$extra" 2>/dev/null || true
    done
  elif [[ "$svc" == "vllm" ]]; then
    for extra in $(pgrep -f "vllm serve .*--port $port" 2>/dev/null || true); do
      any=1; kill_tree "$extra" TERM
    done
  fi

  if (( any == 0 )); then
    rm -f "$pf"
    ok "$svc 未在运行 (port=$port)"
    return 0
  fi

  if ! wait_dead "$svc" 8; then
    warn "$svc 未能在 8s 内优雅退出，执行 SIGKILL..."
    [[ -n "$p" ]] && kill_tree "$p" KILL && kill -KILL "-$p" 2>/dev/null || true
    for lp in $(port_pids "$port"); do
      kill_tree "$lp" KILL
    done
    if [[ "$svc" == "render" ]]; then
      for extra in $(pgrep -f "native-city-worker\.py|CarlaUnreal-Linux-Shipping" 2>/dev/null || true); do
        kill -KILL "$extra" 2>/dev/null || true
      done
    elif [[ "$svc" == "web" ]]; then
      for extra in $(pgrep -f "nav_cap\.web\.baseline_worker" 2>/dev/null || true); do
        kill -KILL "$extra" 2>/dev/null || true
      done
    fi
    sleep 1
  fi
  rm -f "$pf"
  ok "$svc 已停止 (port=$port)"
}

wait_healthy() {
  local svc="$1" timeout="$2" pid="$3" lf="$4" start now elapsed
  start="$(date +%s)"
  while true; do
    if service_health "$svc"; then
      elapsed="$(( $(date +%s) - start ))"
      ok "$svc 已就绪 (${elapsed}s, port=$(service_port "$svc"), pid=$pid)"
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      err "$svc 启动失败（进程已提前退出），最近日志 ($lf)："
      tail -n 25 "$lf" >&2 || true
      return 1
    fi
    now="$(date +%s)"
    elapsed="$(( now - start ))"
    if (( elapsed >= timeout )); then
      err "$svc 等待超时 (${timeout}s)，请检查日志：$lf"
      tail -n 20 "$lf" >&2 || true
      return 1
    fi
    if (( elapsed > 0 && elapsed % 10 == 0 )); then
      info "等待 $svc 就绪中... (${elapsed}s / ${timeout}s)"
    fi
    sleep 1
  done
}

start_service() {
  local svc="$1" pf lf pid
  pf="$(pid_file "$svc")"
  lf="$(log_file "$svc")"

  if service_health "$svc"; then
    pid="$(service_pid "$svc")"
    ok "$svc 已在线，跳过重复启动 (port=$(service_port "$svc"), pid=${pid:-external})"
    return 0
  fi

  # Clear stale non-healthy listener on the same port
  if [[ -n "$(port_pids "$(service_port "$svc")")" ]]; then
    warn "$svc 端口 $(service_port "$svc") 被无响应进程占用，先清理..."
    stop_service "$svc"
  fi

  : > "$lf"
  case "$svc" in
    render)
      info "启动 UE5 + CARLA 渲染服务 (GPU=$RENDER_GPU, port=$RENDER_PORT)..."
      setsid bash "$ROOT_DIR/tools/visual/run.sh" --native --photo-gpu "$RENDER_GPU" --port "$RENDER_PORT" \
        >>"$lf" 2>&1 < /dev/null &
      pid=$!
      echo "$pid" > "$pf"
      wait_healthy render "$WAIT_RENDER_S" "$pid" "$lf"
      ;;
    vllm)
      info "启动共享 Qwen-VL vLLM 服务 (GPU=$VLLM_GPU, port=$VLLM_PORT, model=$VLLM_MODEL)..."
      setsid bash "$ROOT_DIR/scripts/serve_vllm.sh" \
        --gpu "$VLLM_GPU" --port "$VLLM_PORT" --name "$VLLM_MODEL" \
        --model "$VLLM_MODEL_PATH" --max-len "$VLLM_MAX_LEN" --gpu-util "$VLLM_GPU_UTIL" \
        >>"$lf" 2>&1 < /dev/null &
      pid=$!
      echo "$pid" > "$pf"
      wait_healthy vllm "$WAIT_VLLM_S" "$pid" "$lf"
      ;;
    web)
      info "启动 CoaP Web Testing Studio (port=$WEB_PORT, baselines=$BASELINE_DEVICE, vision=GPU$VISION_GPU)..."
      setsid env \
        COAP_WEB_HOST="$WEB_HOST" \
        COAP_WEB_PORT="$WEB_PORT" \
        COAP_RENDER_ENDPOINT="http://127.0.0.1:${RENDER_PORT}" \
        COAP_VLM_URL="http://127.0.0.1:${VLLM_PORT}/v1" \
        COAP_VLM_MODEL="$VLLM_MODEL" \
        COAP_AUX_VLM_URL="http://127.0.0.1:${VLLM_PORT}/v1" \
        COAP_AUX_VLM_MODEL="$VLLM_MODEL" \
        COAP_BASELINE_DEVICE="$BASELINE_DEVICE" \
        COAP_VISION_GPU="$VISION_GPU" \
        COAP_VISION_ASYNC="1" \
        bash "$ROOT_DIR/scripts/run_web_studio.sh" \
        >>"$lf" 2>&1 < /dev/null &
      pid=$!
      echo "$pid" > "$pf"
      wait_healthy web "$WAIT_WEB_S" "$pid" "$lf"
      ;;
  esac
}

show_status() {
  printf "\n%-10s %-8s %-10s %-10s %s\n" "SERVICE" "PORT" "STATUS" "PID" "LOG"
  printf "%-10s %-8s %-10s %-10s %s\n" "-------" "----" "------" "---" "---"
  for svc in render vllm web; do
    local port pid st color
    port="$(service_port "$svc")"
    pid="$(service_pid "$svc")"
    if service_health "$svc"; then
      st="ONLINE"; color="$C_GRN"
    elif [[ -n "$pid" ]]; then
      st="STARTING"; color="$C_YLW"
    else
      st="OFFLINE"; color="$C_RED"
    fi
    printf "%-10s %-8s ${color}%-10s${C_RST} %-10s %s\n" "$svc" "$port" "$st" "${pid:--}" "$(log_file "$svc")"
  done
  echo ""
  if command -v nvidia-smi >/dev/null 2>&1; then
    echo "GPUs:"
    nvidia-smi --query-gpu=index,name,memory.used,memory.total,utilization.gpu --format=csv,noheader \
      | awk -F', ' '{printf "  GPU %s (%s): %s / %s (util %s)\n", $1, $2, $3, $4, $5}'
  fi
  echo ""
  echo "Web Studio URL: http://127.0.0.1:${WEB_PORT}/"
}

show_logs() {
  local target="${1:-all}" lines="${2:-40}"
  if [[ "$target" == "all" ]]; then
    for svc in render vllm web; do
      echo "===== $svc ($(log_file "$svc")) ====="
      [[ -f "$(log_file "$svc")" ]] && tail -n "$lines" "$(log_file "$svc")" || echo "(empty)"
    done
  else
    local lf
    lf="$(log_file "$target")"
    [[ -f "$lf" ]] && tail -n "$lines" "$lf" || echo "No log yet: $lf"
  fi
}

usage() {
  cat <<EOF
AL_Walker CoaP Studio 总控脚本（一键启停 UE5 渲染 + 共享 vLLM + Web 测试台）

用法:
  bash scripts/studio_ctl.sh start   [all|render|vllm|web] [--no-vllm]
  bash scripts/studio_ctl.sh stop    [all|render|vllm|web]    (同 kill)
  bash scripts/studio_ctl.sh restart [all|render|vllm|web] [--no-vllm]
  bash scripts/studio_ctl.sh status
  bash scripts/studio_ctl.sh logs    [render|vllm|web|all] [行数]

默认端口与显存隔离分配:
  render : GPU ${RENDER_GPU} · port ${RENDER_PORT} (UE5 + CARLA 原生渲染)
  vllm   : GPU ${VLLM_GPU} · port ${VLLM_PORT} (${VLLM_MODEL})
  web    : port ${WEB_PORT} (外置基线=${BASELINE_DEVICE}, GDINO=GPU${VISION_GPU})

可用环境变量覆盖:
  COAP_RENDER_GPU, COAP_RENDER_PORT, COAP_VLLM_GPU, COAP_VLLM_PORT,
  COAP_VLLM_MODEL, COAP_VLLM_MODEL_PATH, COAP_WEB_PORT,
  COAP_BASELINE_DEVICE, COAP_VISION_GPU
EOF
}

ACTION="${1:-help}"
shift || true

TARGET="all"
NO_VLLM=0
LOG_LINES="40"
while [[ $# -gt 0 ]]; do
  case "$1" in
    all|render|vllm|web) TARGET="$1"; shift ;;
    --no-vllm) NO_VLLM=1; shift ;;
    -h|--help|help) usage; exit 0 ;;
    *)
      if [[ "$ACTION" == "logs" && "$1" =~ ^[0-9]+$ ]]; then
        LOG_LINES="$1"; shift
      else
        err "未知参数: $1"; usage; exit 1
      fi
      ;;
  esac
done

expand_targets() {
  if [[ "$TARGET" == "all" ]]; then
    if (( NO_VLLM == 1 )); then
      echo "render web"
    else
      echo "render vllm web"
    fi
  else
    echo "$TARGET"
  fi
}

case "$ACTION" in
  start)
    for s in $(expand_targets); do start_service "$s"; done
    show_status
    ;;
  stop|kill)
    # Stop in reverse dependency order: web -> vllm -> render
    if [[ "$TARGET" == "all" ]]; then
      for s in web vllm render; do stop_service "$s"; done
    else
      stop_service "$TARGET"
    fi
    show_status
    ;;
  restart)
    if [[ "$TARGET" == "all" ]]; then
      for s in web vllm render; do
        (( NO_VLLM == 1 )) && [[ "$s" == "vllm" ]] && continue
        stop_service "$s"
      done
    else
      stop_service "$TARGET"
    fi
    for s in $(expand_targets); do start_service "$s"; done
    show_status
    ;;
  status)
    show_status
    ;;
  logs)
    show_logs "$TARGET" "$LOG_LINES"
    ;;
  *)
    usage
    exit 1
    ;;
esac
