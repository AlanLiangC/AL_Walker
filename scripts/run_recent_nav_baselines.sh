#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/eden/env.sh

usage() {
  printf 'Usage: %s --output DIR [--episodes IDS] [--worker URL,DEVICE] [--x-navdp] [--max-steps N]\n' "$0"
  printf 'Pass one --worker per independent render service. The default is http://127.0.0.1:8771,cuda:0.\n'
}

episodes=native-02-e02
output=
max_steps=8000
x_navdp=0
workers=()
while (( $# )); do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --x-navdp) x_navdp=1; shift ;;
    --episodes|--output|--worker|--max-steps)
      if [[ $# -lt 2 || -z "$2" || "$2" == --* ]]; then usage >&2; exit 2; fi
      case "$1" in
        --episodes) episodes="$2" ;;
        --output) output="$2" ;;
        --worker) workers+=("$2") ;;
        --max-steps) max_steps="$2" ;;
      esac
      shift 2 ;;
    *) usage >&2; exit 2 ;;
  esac
done
if [[ -z "$output" ]]; then usage >&2; exit 2; fi
if (( ${#workers[@]} == 0 )); then workers=(http://127.0.0.1:8771,cuda:0); fi

declare -A endpoints=()
for worker in "${workers[@]}"; do
  endpoint="${worker%,*}"
  device="${worker##*,}"
  if [[ "$endpoint" != http://* && "$endpoint" != https://* ]] ||
     [[ ! "$device" =~ ^(cpu|cuda(:[0-9]+)?)$ ]]; then
    printf 'Expected --worker URL,DEVICE, got %s\n' "$worker" >&2
    exit 2
  fi
  endpoint="${endpoint%/}"
  if [[ -n "${endpoints[$endpoint]:-}" ]]; then
    printf 'Use one worker per render service (%s)\n' "$endpoint" >&2
    exit 2
  fi
  endpoints["$endpoint"]=1
done

mkdir -p "$(dirname "$output")"
mkdir -- "$output"
policies=(flowpilot s2e-bc citywalker mbra)
if (( x_navdp )); then policies+=(x-navdp); fi
pids=()
trap 'if (( ${#pids[@]} )); then kill "${pids[@]}" 2>/dev/null || true; wait || true; fi; exit 130' INT TERM
status=0
for (( first=0; first<${#policies[@]}; first+=${#workers[@]} )); do
  pids=()
  for (( slot=0; slot<${#workers[@]} && first+slot<${#policies[@]}; slot++ )); do
    policy="${policies[first+slot]}"
    worker="${workers[slot]}"
    bash scripts/run_nav_baselines.sh --policy "$policy" --episodes "$episodes" \
      --endpoint "${worker%,*}" --device "${worker##*,}" --ticks 1 --max-steps "$max_steps" \
      --record-video --output "$output/$policy" > "$output/$policy.log" 2>&1 &
    pids+=("$!")
  done
  for slot in "${!pids[@]}"; do
    policy="${policies[first+slot]}"
    if wait "${pids[slot]}"; then
      printf '%s\n' "$policy"
      cat "$output/$policy.log"
    else
      printf '%s failed. See %s/%s.log\n' "$policy" "$output" "$policy" >&2
      status=1
    fi
  done
done
pids=()
"$EDEN_PY" - "$output" "${policies[@]}" <<'PY'
import json
from pathlib import Path
import sys

output = Path(sys.argv[1])
policies = {}
for policy in sys.argv[2:]:
    result = output / policy / "results.json"
    if result.is_file():
        policies[policy] = json.loads(result.read_text())
    else:
        policies[policy] = {"error_log": f"{policy}.log"}
partial = output / "results.tmp"
partial.write_text(json.dumps({"policies": policies}, indent=2, ensure_ascii=False) + "\n")
partial.replace(output / "results.json")
PY
exit "$status"
