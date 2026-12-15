#!/usr/bin/env bash
# Run the current CoCo policy (method key "coap") on CityNav with rendered RGB-D.
set -euo pipefail
launcher_dir=$(cd -- "$(dirname -- "$0")" && pwd -P)
if [[ -f "$launcher_dir/../tools/eden/env.sh" ]]; then
  cd "$launcher_dir/.."
elif [[ -f "$launcher_dir/tools/eden/env.sh" ]]; then
  cd "$launcher_dir"
elif [[ ! -f tools/eden/env.sh ]]; then
  echo "Run this script from the AL_Walker project root or put it in scripts/." >&2
  exit 2
fi
source tools/eden/env.sh

usage() {
  cat <<'HELP'
bash scripts/run_citynav_8gpu.sh [options]
  --dry-run               Check the split and show GPU, port and worker assignments
  --smoke                 Eight validation episodes, 10 steps each, separate output
  --gpu-ids 0,1,...,7     Physical GPU indices (fewer allowed only for --smoke)
  --replicas N            Render processes per render GPU (default 2, smoke 1)
  --render-port-base N    First Eden HTTP port (default 18771)
  --carla-port-base N     First CARLA port (default 24600)
  --output PATH           Default .eden/results/citynav_coap_v<VERSION>_{test,smoke}
                          Re-run the same command to resume an interrupted run
Local render service failures (HTTP 502/503/504) get up to two automatic
restarts. Scored episodes are retained, including unsuccessful episodes.
HELP
}
fail() { printf '%s\n' "$*" >&2; exit 2; }

ids="0,1,2,3,4,5,6,7"
replicas="" output="" render_port="" carla_port=""
smoke=0 dry=0
while (($#)); do
  case "$1" in
    --dry-run) dry=1; shift ;;
    --smoke) smoke=1; shift ;;
    --gpu-ids) ids="${2:?missing GPU indices}"; shift 2 ;;
    --replicas) replicas="${2:?missing replica count}"; shift 2 ;;
    --render-port-base) render_port="${2:?missing HTTP port}"; shift 2 ;;
    --carla-port-base) carla_port="${2:?missing CARLA port}"; shift 2 ;;
    --output) output="${2:?missing output directory}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; fail "Unknown option $1" ;;
  esac
done
[[ "$ids" =~ ^(0|[1-9][0-9]*)(,(0|[1-9][0-9]*))*$ ]] || fail "Expected numeric GPU indices"
IFS=, read -ra gpus <<< "$ids"
declare -A seen=()
for g in "${gpus[@]}"; do
  [[ -z "${seen[$g]:-}" ]] || fail "Duplicate GPU $g"
  seen[$g]=1
done

split=test steps=6000 episode_ids=""
selection=()
requested_replicas="$replicas"
if ((smoke)); then
  split=validation steps=10
  episode_ids=native-04-s06,campus-07-s15,plaza-07-s11,park-07-s06,transit-07-s06,school-07-s02,depot-07-e16,market-07-s06
  selection+=(--ids "$episode_ids")
  replicas="${replicas:-1}"
  suffix=smoke
else
  ((${#gpus[@]} == 8)) || fail "The full CityNav run requires 8 distinct GPUs"
  replicas="${replicas:-2}"
  suffix=test
fi
[[ "$replicas" =~ ^[1-9][0-9]{0,3}$ ]] || fail "Expected a positive integer for --replicas"
for port in "$render_port" "$carla_port"; do
  [[ -z "$port" || "$port" =~ ^[1-9][0-9]{0,4}$ ]] || fail "Expected a numeric TCP port"
done
version=$("$EDEN_PY" -c 'from nav_cap import COAP_VERSION; print(COAP_VERSION)')
output="${output:-.eden/results/citynav_coap_v${version}_${suffix}}"

# The renderer uses physical indices. Keep CUDA's logical indices aligned with
# those indices for policy workers and never select a device outside a mask.
if ((!dry)); then
  command -v nvidia-smi >/dev/null || fail "nvidia-smi is required"
  available=$(nvidia-smi --query-gpu=index --format=csv,noheader,nounits)
  for g in "${gpus[@]}"; do
    grep -Fxq "$g" <<< "$available" || fail "GPU $g is unavailable. Use --dry-run to inspect the plan."
  done
  if [[ -v CUDA_VISIBLE_DEVICES ]]; then
    IFS=, read -ra visible <<< "$CUDA_VISIBLE_DEVICES"
    for g in "${gpus[@]}"; do
      [[ "${visible[$g]:-}" == "$g" ]] || fail "GPU $g is hidden or remapped by CUDA_VISIBLE_DEVICES"
    done
  fi
  [[ -s "$CITYNAV_EDEN_ROOT/carla/map.json" && -s "$CITYNAV_EDEN_ROOT/unreal/project/Binaries/Linux/libUnrealEditor-CityNavUE.so" ]] ||
    fail "Prepare the CARLA and UE5 renderers before launching CityNav"
else
  selection+=(--dry-run)
fi

# Check the exact IDs, including the track assignment, before starting renderers.
check_split() {
  "$EDEN_PY" - "$1" "$split" "$output" "$episode_ids" "$steps" <<'PY'
from collections import Counter
from pathlib import Path
import json, sys
from nav_cap import COAP_VERSION
from scripts.benchmark_orchestrator import coap_source_sha256, select_episodes

stage, split, directory, ids, step_limit = sys.argv[1:]
if json.loads(Path("nav_cap/skills/evolved/skill_registry.json").read_text())["version"] != COAP_VERSION:
    sys.exit("The policy and installed skill registry do not match")
episodes = select_episodes(split, ids, 0, "all")
expected = {e["id"]: e for e in episodes}
n = 500 if split == "test" else 8
tracks = Counter(e["evalTrack"] for e in episodes)
if len(episodes) != n or len(expected) != n or any(e["split"] != split for e in episodes):
    sys.exit(f"Unexpected {split} selection")
if split == "test" and tracks != {"track-a": 235, "track-b": 179, "track-c": 86}:
    sys.exit(f"Unexpected CityNav track counts {tracks}")
root = Path(directory)
out = root / "coap"
recorded = {p.parent.name for p in out.glob("*/result.json")}
if any(f.parent.parent != out for f in root.glob("*/*/result.json")):
    sys.exit("Use a dedicated --output without runs from other methods")
if recorded - expected.keys():
    sys.exit("Output contains episodes outside this selection. Choose a separate --output.")
protocol = out / "_protocol.json"
previous = json.loads(protocol.read_text()) if protocol.is_file() else None
policy = coap_source_sha256((previous or {}).get("coap_source_sha256"))
if previous is not None:
    required = dict(method="coap", split=split, track="auto", robot="go2", ticks=2,
                    max_steps=int(step_limit), clock_mode="step-locked", deadlock_seconds=0,
                    record_trace=True, presentation="cinematic", exact_pose=True, shield=False,
                    coap_version=COAP_VERSION, coap_source_sha256=policy)
    changed = [key for key, value in required.items() if previous.get(key) != value]
    if changed:
        sys.exit(f"Output has different {', '.join(changed)}. Choose a separate --output.")
elif recorded or stage == "finish":
    sys.exit(f"Missing {protocol}. Choose a separate --output.")
print(f"CoCo registry {COAP_VERSION} · {policy[:12]} · {split} · {n} episodes · {dict(sorted(tracks.items()))}")
if stage == "finish":
    if recorded != expected.keys():
        sys.exit("Missing episode results")
    for eid, ep in expected.items():
        folder = out / eid
        d = json.loads((folder / "result.json").read_text())
        result = d["result"]
        sensors = d["sensor_frames"]
        # completed describes the environment terminal flag. A rollout that
        # reaches the configured cap is also a valid, scored timeout.
        at_limit = result["reason"] == "step-limit" and result["steps"] == int(step_limit)
        if not ((folder / ".done").is_file() and (folder / "trace.jsonl.gz").stat().st_size
                and d["seed"] == d["planner_seed"] == ep["seed"] and d["eval_track"] == ep["evalTrack"]
                and (d["completed"] or at_limit) and d["clock_mode"] == "step-locked"
                and result["robot_id"] == "go2" and result["mode"] == "coap"
                and d["registry_version"] == COAP_VERSION and result["episode_id"] == eid
                and result["presentation"] == "cinematic"
                and sensors["rgb"] == sensors["depth"] == result["steps"] > 0):
            sys.exit(f"Invalid or incomplete episode {eid}")
    report = root / "report" / "benchmark_summary.json"
    summary = json.loads(report.read_text())["methods"]
    if set(summary) != {"coap"} or summary["coap"]["overall"]["n"] != n:
        sys.exit("Leaderboard does not cover exactly this CoCo run")
    print(f"Verified all {n} records in {report}")
PY
}
check_split start

# CARLA opens its RPC and streaming ports lazily. Check both blocks before
# starting any GPU process. Explicit bases are never silently moved.
ports=$("$EDEN_PY" - "$render_port" "$carla_port" "$((${#gpus[@]} * replicas))" "$dry" <<'PY'
import socket
import sys

http, carla, count, dry = sys.argv[1:]
count = int(count)
reserved = set()

def choose(label, requested, default, offsets):
    candidates = [int(requested)] if requested else range(default, 32000, 200)
    for base in candidates:
        if base + offsets[-1] > 65535:
            break
        ports = {base + offset for offset in offsets}
        if ports & reserved:
            continue
        if dry == "0":
            try:
                for port in sorted(ports):
                    with socket.socket() as sock:
                        sock.bind(("0.0.0.0", port))
            except OSError:
                continue
        reserved.update(ports)
        return base
    sys.exit(f"Unavailable, overlapping or invalid {label} ports. Set --{label}-port-base.")

rpc = [10*i + j for i in range(count) for j in range(3)]
if carla:
    c = choose("carla", carla, 24600, rpc)
h = choose("render", http, 18771, range(count))
if not carla:
    c = choose("carla", carla, 24600, rpc)
print(h, c)
PY
)
read -r render_port carla_port <<< "$ports"
printf 'Results in %s\n' "$output"
run_batch() {
  bash scripts/run_full_benchmark.sh \
    --gpus "${#gpus[@]}" --gpu-ids "$ids" --method coap --split "$split" \
    --track auto --robot go2 --ticks 2 --max-steps "$steps" --deadlock-seconds 0 \
    --clock-mode step-locked --presentation cinematic --record-trace \
    --render-queue --render-replicas-per-gpu "$replicas" \
    --render-port-base "$render_port" --carla-port-base "$carla_port" \
    --output "$output" "${selection[@]}"
}
if ((dry)); then
  run_batch
  exit 0
fi

# A renderer can drop its capture socket after the HTTP health check. The
# orchestrator revalidates the protocol and skips every completed episode.
mkdir -p "$output/_logs"
for attempt in 1 2 3; do
  log=$(mktemp "$output/_logs/launch.XXXXXXXX")
  if run_batch 2>&1 | tee "$log"; then
    break
  else
    status=$?
  fi
  if ((attempt == 3 || status >= 128)) ||
      ! grep -Eq '^requests\.exceptions\.HTTPError: 50[234] .*http://(127\.0\.0\.1|localhost):[0-9]+/eden/photo/frame([? ].*)?$' "$log"; then
    exit "$status"
  fi
  for file in "$output"/_logs/render_gpu*.log; do
    if [[ -e "$file" ]]; then cp "$file" "$log.${file##*/}"; fi
  done
  if [[ -z "$requested_replicas" ]]; then replicas=1; fi
  printf 'Render service failed. Restart %d/2 with %s renderer(s) per GPU. Log %s\n' \
    "$attempt" "$replicas" "$log" >&2
  sleep 5
  check_split start
done
check_split finish
printf 'Leaderboard %s/report/leaderboard.md\n' "$output"
