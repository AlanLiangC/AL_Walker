#!/usr/bin/env bash
# Unified lifecycle manager for ABotN-Bench 3DGS Studio stack:
#   1. render : 3DGS Dynamic Scene Render Server (default GPU 0, port 7036, 38 unified scenes)
#   2. vllm   : Optional shared Qwen2.5-VL-7B vLLM server (default GPU 1, port 8878)
#   3. web    : ABotN-Bench Interactive Web Studio (default port 8792, baselines on cuda:2)
#
# Usage:
#   bash scripts/abotn_ctl.sh start   [all|render|vllm|web] [--with-vllm]
#   bash scripts/abotn_ctl.sh stop    [all|render|vllm|web]    (alias: kill)
#   bash scripts/abotn_ctl.sh restart [all|render|vllm|web] [--with-vllm]
#   bash scripts/abotn_ctl.sh status
#   bash scripts/abotn_ctl.sh logs    [render|vllm|web|all] [N]

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

RUN_DIR="${ABOTN_RUN_DIR:-$ROOT_DIR/.eden/run/abotn_studio}"
LOG_DIR="$RUN_DIR/logs"
mkdir -p "$RUN_DIR" "$LOG_DIR"

RENDER_PORT="${ABOTN_RENDER_PORT:-7036}"
RENDER_GPUS="${ABOTN_RENDER_GPUS:-0}"
MAX_SCENES_PER_GPU="${ABOTN_MAX_SCENES_PER_GPU:-4}"
VLLM_PORT="${COAP_VLLM_PORT:-8878}"
VLLM_GPU="${COAP_VLLM_GPU:-1}"
VLLM_MODEL="${COAP_VLLM_MODEL:-gpt-roam-qwen}"
VLLM_MODEL_PATH="${COAP_VLLM_MODEL_PATH:-/inspire/hdd/global_public/public_models/Qwen/Qwen2.5-VL-7B-Instruct}"
WEB_HOST="${ABOTN_WEB_HOST:-0.0.0.0}"
WEB_PORT="${ABOTN_WEB_PORT:-8792}"
BASELINE_DEVICE="${ABOTN_BASELINE_DEVICE:-cuda:2}"

info() { printf "[abotn] %s\n" "$*"; }
ok()   { printf "[  OK ] %s\n" "$*"; }
warn() { printf "[ WARN] %s\n" "$*"; }
err()  { printf "[ FAIL] %s\n" "$*" >&2; }

pid_file() { echo "$RUN_DIR/$1.pid"; }
log_file() { echo "$LOG_DIR/$1.log"; }

port_pids() {
  local port="$1"
  ss -tlnp 2>/dev/null | awk -v p=":$port" '$4 ~ (p "$") {print $0}' \
    | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true
}

http_probe() {
  local url="$1"
  local code
  code="$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 2 "$url" 2>/dev/null || echo 000)"
  [[ "$code" =~ ^[0-9]+$ ]] && (( code >= 200 && code < 400 ))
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
    render) http_probe "http://127.0.0.1:${RENDER_PORT}/ping" ;;
    vllm)   http_probe "http://127.0.0.1:${VLLM_PORT}/v1/models" ;;
    web)    http_probe "http://127.0.0.1:${WEB_PORT}/api/status" ;;
  esac
}

service_pid() {
  local svc="$1" pf p
  pf="$(pid_file "$svc")"
  if [[ -f "$pf" ]]; then
    p="$(cat "$pf" 2>/dev/null || true)"
    if [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null; then
      echo "$p"; return 0
    fi
  fi
  p="$(port_pids "$(service_port "$svc")" | head -n 1 || true)"
  [[ -n "$p" ]] && echo "$p" || true
}

kill_tree() {
  local pid="$1" sig="${2:-TERM}" children
  [[ -z "$pid" ]] && return 0
  children="$(pgrep -P "$pid" 2>/dev/null || true)"
  for c in $children; do kill_tree "$c" "$sig"; done
  kill "-$sig" "$pid" 2>/dev/null || true
}

stop_one() {
  local svc="$1" pf p pids
  pf="$(pid_file "$svc")"
  p="$(service_pid "$svc")"
  pids="$(port_pids "$(service_port "$svc")")"
  if [[ -z "$p" && -z "$pids" ]]; then
    rm -f "$pf"
    info "$svc 未运行"
    return 0
  fi
  info "停止 $svc (port $(service_port "$svc"))..."
  [[ -n "$p" ]] && kill_tree "$p" TERM
  for pp in $pids; do kill_tree "$pp" TERM; done
  sleep 2
  pids="$(port_pids "$(service_port "$svc")")"
  for pp in $pids; do kill_tree "$pp" KILL; done
  rm -f "$pf"
  ok "$svc 已停止"
}

wait_healthy() {
  local svc="$1" timeout="$2" i
  for ((i=0; i<timeout; i++)); do
    if service_health "$svc"; then return 0; fi
    sleep 1
  done
  return 1
}

start_one() {
  local svc="$1" lf pf
  lf="$(log_file "$svc")"
  pf="$(pid_file "$svc")"
  if service_health "$svc"; then
    ok "$svc 已在线 (port $(service_port "$svc"), pid $(service_pid "$svc"))"
    return 0
  fi

  case "$svc" in
    render)
      info "启动 3DGS Render Server (GPU $RENDER_GPUS, port $RENDER_PORT, max_scenes/gpu=$MAX_SCENES_PER_GPU)..."
      setsid nohup bash "$ROOT_DIR/scripts/run_abotn_render_server.sh" \
        --port "$RENDER_PORT" --gpus "$RENDER_GPUS" --max_scenes_per_gpu "$MAX_SCENES_PER_GPU" \
        >"$lf" 2>&1 </dev/null &
      echo $! > "$pf"
      wait_healthy render 60 || { err "render 启动失败，查看日志 $lf"; tail -n 30 "$lf" >&2; return 1; }
      ok "3DGS Render Server 就绪: http://127.0.0.1:${RENDER_PORT}/ping"
      ;;
    vllm)
      info "启动共享 vLLM (GPU $VLLM_GPU, port $VLLM_PORT, model=$VLLM_MODEL)..."
      setsid nohup bash "$ROOT_DIR/scripts/serve_vllm.sh" \
        --gpu "$VLLM_GPU" --port "$VLLM_PORT" --name "$VLLM_MODEL" \
        --model "$VLLM_MODEL_PATH" --max-len 8192 --gpu-util 0.45 \
        >"$lf" 2>&1 </dev/null &
      echo $! > "$pf"
      wait_healthy vllm 180 || { err "vllm 启动失败，查看日志 $lf"; return 1; }
      ok "vLLM 就绪: http://127.0.0.1:${VLLM_PORT}/v1"
      ;;
    web)
      info "启动 ABotN-Bench Web Studio (port $WEB_PORT, device=$BASELINE_DEVICE)..."
      setsid nohup bash -c "
        cd '$ROOT_DIR'
        source tools/eden/env.sh
        export PYTHONPATH=".:$ROOT_DIR/.eden/social/python:$ROOT_DIR/.eden/abotn_bench/ABot-Navigation:\$PYTHONPATH"
        export NO_PROXY=\"\${NO_PROXY:+\$NO_PROXY,}localhost,127.0.0.1,::1\"
        exec \"\$EDEN_PY\" abotn_bench/web/server.py \
          --host '$WEB_HOST' --port '$WEB_PORT' \
          --render-url 'http://127.0.0.1:${RENDER_PORT}/render_gs' \
          --device '$BASELINE_DEVICE' \
          --vlm-url 'http://127.0.0.1:${VLLM_PORT}/v1' \
          --vlm-model '$VLLM_MODEL'
      " >"$lf" 2>&1 </dev/null &
      echo $! > "$pf"
      wait_healthy web 45 || { err "web 启动失败，查看日志 $lf"; tail -n 30 "$lf" >&2; return 1; }
      ok "ABotN-Bench Web Studio 就绪: http://127.0.0.1:${WEB_PORT}/"
      ;;
  esac
}

status_all() {
  for svc in render vllm web; do
    local p st
    p="$(service_pid "$svc")"
    if service_health "$svc"; then st="ONLINE"; else st="OFFLINE"; fi
    printf "  %-8s port=%-5s state=%-7s pid=%-8s log=%s\n" "$svc" "$(service_port "$svc")" "$st" "${p:--}" "$(log_file "$svc")"
  done
}

CMD="${1:-status}"
shift || true
TARGET="${1:-all}"
WITH_VLLM=0
for arg in "$@"; do
  [[ "$arg" == "--with-vllm" ]] && WITH_VLLM=1
done
[[ "$TARGET" == "--with-vllm" ]] && TARGET="all"

case "$CMD" in
  start)
    if [[ "$TARGET" == "all" ]]; then
      start_one render
      (( WITH_VLLM == 1 )) && start_one vllm || true
      start_one web
    else
      start_one "$TARGET"
    fi
    ;;
  stop|kill)
    if [[ "$TARGET" == "all" ]]; then
      stop_one web; stop_one vllm; stop_one render
    else
      stop_one "$TARGET"
    fi
    ;;
  restart)
    if [[ "$TARGET" == "all" ]]; then
      stop_one web; (( WITH_VLLM == 1 )) && stop_one vllm || true; stop_one render
      start_one render; (( WITH_VLLM == 1 )) && start_one vllm || true; start_one web
    else
      stop_one "$TARGET"; start_one "$TARGET"
    fi
    ;;
  status)
    status_all
    ;;
  logs)
    SVC="${1:-web}"
    LINES="${2:-50}"
    if [[ "$SVC" == "all" ]]; then
      for s in render vllm web; do
        echo "=== $s ==="; tail -n "$LINES" "$(log_file "$s")" 2>/dev/null || true
      done
    else
      tail -n "$LINES" "$(log_file "$SVC")"
    fi
    ;;
  *)
    echo "Usage: bash scripts/abotn_ctl.sh {start|stop|kill|restart|status|logs} [all|render|vllm|web] [--with-vllm]"
    exit 1
    ;;
esac
