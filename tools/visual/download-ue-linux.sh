#!/usr/bin/env bash
set -euo pipefail

projects_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../../.." && pwd -P)
download_dir="$projects_dir/pure_projects"
archive="$download_dir/Linux_Unreal_Engine_5.9.0_preview-2.zip"
partial="$archive.part"
expected_bytes=44258380117
object_url="https://ucs-blob-store.s3-accelerate.amazonaws.com/blobs/0c/57/3d81-872d-481b-8200-e71bd13ab798"

mkdir -p -- "$download_dir"
exec 9>"$archive.lock"
if ! flock -n 9; then
  printf '已有下载或校验进程在处理这个安装包。\n' >&2
  exit 1
fi

if [[ -e "$archive" ]]; then
  if [[ $(stat -c %s -- "$archive") == "$expected_bytes" ]]; then
    printf '安装包已存在：%s\n' "$archive"
    exit 0
  fi
  printf '目标文件已存在且大小不符：%s\n' "$archive" >&2
  exit 1
fi

downloaded_bytes=0
if [[ -e "$partial" ]]; then
  downloaded_bytes=$(stat -c %s -- "$partial")
fi
if (( downloaded_bytes > expected_bytes )); then
  printf '续传文件大于预期大小，请先检查 %s\n' "$partial" >&2
  exit 1
fi

if (( downloaded_bytes < expected_bytes )); then
  IFS= read -rs -p '粘贴 UE 5.9 Preview 2 主包的完整下载链接并回车：' download_url || exit 1
  printf '\n'
  if [[ "$download_url" != "$object_url"\?* || "$download_url" == *'"'* || "$download_url" == *'\'* ]]; then
    printf '请从 Epic 复制 UE 5.9 Preview 2 Linux 主包的实际下载链接。\n' >&2
    exit 1
  fi

  printf '直连下载到 %s\n已保留 %s / %s 字节。\n' "$partial" "$downloaded_bytes" "$expected_bytes"
  printf 'url = "%s"\n' "$download_url" |
    curl -q --noproxy '*' --proxy '' --proto '=https' --proto-redir '=https' \
      --config - --globoff --fail --location --retry 3 --connect-timeout 20 \
      --continue-at - --output "$partial"
fi

if [[ $(stat -c %s -- "$partial") != "$expected_bytes" ]]; then
  printf '下载文件大小与 S3 报告的大小不符：%s\n' "$partial" >&2
  exit 1
fi

printf '下载完成，正在校验 ZIP。\n'
unzip -tq "$partial"
mv -- "$partial" "$archive"
printf '已保存：%s\n' "$archive"
