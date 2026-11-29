#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source tools/eden/env.sh
native_root="$CITYNAV_EDEN_ROOT/carla"
additional_maps=false
if [ "${1:-}" = --additional-maps ]; then
  additional_maps=true
  shift
fi
if [ "$#" -gt 0 ]; then
  printf 'Usage: bash tools/visual/prepare-native-city.sh [--additional-maps]\n' >&2
  exit 2
fi
if [ ! -f "$native_root/release/.extracted" ] || [ ! -s "$native_root/source.json" ]; then
  python tools/visual/fetch-native-city.py --root "$native_root"
fi
mkdir -p "$native_root/release"
if [ ! -f "$native_root/release/.extracted" ]; then
  tar -I pigz -xf "$native_root/CARLA_1.0.tar.gz" -C "$native_root/release"
  touch "$native_root/release/.extracted"
fi
server="$(find "$native_root/release" -name CarlaUnreal.sh -type f -printf '%h\n' -quit)"
pack="$server/CarlaUnreal/Packs/AdditionalMaps/carla-pack.json"
if $additional_maps; then
  if [ ! -s "$pack" ] || [ ! -s "$native_root/additional-maps-source.json" ]; then
    python tools/visual/fetch-native-city.py --root "$native_root" --additional-maps
  fi
  if [ ! -s "$pack" ]; then
    python "$server/Tools/carla_pack.py" install "$native_root/AdditionalMaps_1.0.tar.gz" --server "$server"
  fi
fi
wheel="$(find "$native_root/release" -type f -name '*cp312*manylinux*x86_64.whl' -print -quit)"
if [ -z "$wheel" ]; then
  wheel="$(find "$native_root/release" -type f -name '*cp312*linux*x86_64.whl' -print -quit)"
fi
if [ -z "$wheel" ]; then
  printf 'The official package has no Python 3.12 Linux wheel.\n' >&2
  exit 1
fi
uv pip install --python "$EDEN_PY" --target "$native_root/python" --no-deps "$wheel"
node --input-type=module - "$native_root" "$pack" <<'JS'
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { nativeMaps } from './src/native-maps.mjs';

const root = process.argv[2];
const source = JSON.parse(readFileSync(join(root, 'source.json'), 'utf8'));
const additionalPath = join(root, 'additional-maps-source.json');
const additionalSource = existsSync(process.argv[3]) && existsSync(additionalPath)
  ? JSON.parse(readFileSync(additionalPath, 'utf8')) : undefined;
mkdirSync(join(root, 'maps'), { recursive: true });
for (const [name, map] of nativeMaps) {
  const town = basename(name);
  const provenance = town === 'Town_C' ? additionalSource : source;
  if (!provenance) continue;
  if (provenance.sha256 !== map.source.sha256) throw new Error(`CARLA release does not match ${town}`);
  const target = town === 'Town10HD_Opt' ? join(root, 'map.json') : join(root, 'maps', town + '.json');
  const pending = target + '-' + process.pid + '.tmp';
  writeFileSync(pending, JSON.stringify(map) + '\n');
  renameSync(pending, target);
}
JS
printf 'Native city prepared. Start with: bash tools/visual/run.sh --native\n'
