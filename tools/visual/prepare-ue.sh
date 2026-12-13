#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source tools/eden/env.sh

engine="$(realpath -m -- "${CITYNAV_UE_ROOT:-../../pure_projects/UE_5.9.0-preview-2}")"
runtime="$CITYNAV_EDEN_ROOT/unreal"
project="$runtime/project"
dotnet="$engine/Engine/Binaries/ThirdParty/DotNet/10.0/linux-x64/dotnet"
ubt="$engine/Engine/Binaries/DotNET/UnrealBuildTool/UnrealBuildTool.dll"
if [[ ! -x "$engine/Engine/Binaries/Linux/UnrealEditor" || ! -x "$dotnet" || ! -s "$ubt" ]]; then
  printf 'UE 5.9 安装目录尚未准备完成：%s\n' "$engine" >&2
  exit 1
fi
if [[ ! -d "$CITYNAV_EDEN_ROOT/junction/usd/pxr" || ! -x "$EDEN_PY" ]]; then
  bash tools/visual/prepare-junction.sh --runtime
fi
mkdir -p "$project/Saved" "$runtime"/{dotnet,ddc,xdg-cache,xdg-config,xdg-data,xdg-runtime,tmp,user/Saved/Logs}
cp -a tools/visual/unreal/. "$project/"
chmod 700 "$runtime/xdg-runtime"
if [[ "$(id -u)" = 0 ]]; then
  chown -R 65534:65534 "$project"
  # Editor caches contain many small files and are already written by this UID.
  for directory in "$runtime"/{ddc,xdg-cache,xdg-config,xdg-data,xdg-runtime,tmp,user}; do
    if [[ "$(stat -c '%u:%g' "$directory")" != 65534:65534 ]]; then
      chown -R 65534:65534 "$directory"
    fi
  done
fi
export DOTNET_CLI_HOME="$runtime/dotnet"
export NUGET_PACKAGES="$runtime/dotnet/packages"
export DOTNET_CLI_TELEMETRY_OPTOUT=1
export DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export DOTNET_MULTILEVEL_LOOKUP=0
cd "$engine"
"$dotnet" "$ubt" CityNavUEEditor Linux Development -Project="$project/CityNavUE.uproject" \
  -NoHotReload -NoUBTMakefiles -NoUBA -MaxParallelActions=8 -Log="$runtime/build.log"
