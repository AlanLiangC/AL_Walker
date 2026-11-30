#!/usr/bin/env bash
set -euo pipefail
project="$(cd -- "$(dirname -- "$0")/../.." && pwd -P)"
python=/usr/bin/python3
if ! "$python" -I -c 'from os import pidfd_open; from signal import pidfd_send_signal' 2>/dev/null; then
  python=python3
fi

exec "$python" -I - "$project" "$@" <<'PY'
import argparse
from collections import defaultdict
import os
from pathlib import Path
import select
import signal
import sys
import time

parser = argparse.ArgumentParser(prog="kill.sh", description="停止当前工作区的 CityNav 仿真服务和渲染进程。")
parser.add_argument("--dry-run", action="store_true", help="仅列出将停止的进程")
args = parser.parse_args(sys.argv[2:])
project = Path(sys.argv[1])
visual = project / "tools/visual"
worker_names = {
    "native-city-worker.py", "unreal-worker.py", "unrealzoo-city-worker.py", "rtx-worker.py", "cycles-worker.py",
    "check-unrealzoo.py", "export-unrealzoo-city.py", "export-native-city.py",
}


def read_stat(proc):
    fields = (proc / "stat").read_text().rpartition(") ")[2].split()
    return int(fields[1]), int(fields[19])  # PPID and process start time


def owned_process(proc, argv):
    executable = Path(argv[0])
    if executable.name.startswith("python") or executable.name == "blender":
        try:
            cwd = (proc / "cwd").readlink()
        except OSError:
            cwd = None
        if executable.name == "blender":
            script = next((Path(value) for flag, value in zip(argv, argv[1:]) if flag == "--python"), None)
        else:
            options = iter(argv[1:])
            script = None
            for option in options:
                if option == "-m":
                    if next(options, None) == "services.eden.server" and cwd == project:
                        return "CityNav 服务"
                    return None
                if option == "-c":
                    return None
                if option in ("-W", "-X"):
                    next(options, None)
                elif not option.startswith("-"):
                    script = Path(option)
                    break
        if script and script.name in worker_names and (script.is_absolute() or cwd is not None):
            if (script if script.is_absolute() else cwd / script).resolve().parent == visual:
                return script.name

    if "-renderoffscreen" not in (arg.lower() for arg in argv[1:]):
        return None
    if executable.name in {"CarlaUnreal", "CarlaUnreal-Linux-Shipping", "UnrealZoo_UE5_7"}:
        if project in executable.parents:
            return executable.name
    if executable.name == "UnrealEditor":
        for arg in argv[1:]:
            path = Path(arg)
            if path.name == "CityNavUE.uproject" and project in path.parents:
                return "CityNav UnrealEditor"
    return None


children = defaultdict(list)
processes = {}
selected = {}
for proc in Path("/proc").iterdir():
    if not proc.name.isdecimal():
        continue
    try:
        parent, started = read_stat(proc)
        argv = os.fsdecode((proc / "cmdline").read_bytes()).rstrip("\0").split("\0")
    except (OSError, ValueError, IndexError):
        continue
    pid = int(proc.name)
    children[parent].append(pid)
    processes[pid] = (parent, started, Path(argv[0]).name)
    if argv[0] and (label := owned_process(proc, argv)):
        selected[pid] = label

pending = list(selected)
while pending:
    for child in children[pending.pop()]:
        if child != os.getpid() and child not in selected:
            selected[child] = processes[child][2] or "子进程"
            pending.append(child)

if not selected:
    print("当前工作区没有运行中的 CityNav 仿真进程。")
    sys.exit(0)

for pid, label in sorted(selected.items()):
    print(f"{'将停止' if args.dry_run else '停止'} {pid}  {label}", flush=True)
if args.dry_run:
    sys.exit(0)

# A pidfd keeps signals tied to the inspected process even if its PID is reused.
if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
    sys.exit("停止进程需要支持 pidfd 的 Linux Python 3.9 或更新版本。")
poller = select.poll()
handles = {}
for pid in selected:
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        continue
    try:
        if read_stat(Path(f"/proc/{pid}"))[1] != processes[pid][1]:
            os.close(fd)
            continue
    except (OSError, ValueError, IndexError):
        os.close(fd)
        continue
    poller.register(fd, select.POLLIN)
    handles[fd] = pid


def send(sig, descriptors):
    for fd in descriptors:
        try:
            signal.pidfd_send_signal(fd, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            print(f"无权限停止进程 {handles[fd]}。", file=sys.stderr)


def wait(seconds):
    deadline = time.monotonic() + seconds
    while handles:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        for fd, _ in poller.poll(max(1, int(remaining * 1000))):
            poller.unregister(fd)
            os.close(fd)
            del handles[fd]


active = set(handles.values())
send(signal.SIGTERM, [fd for fd, pid in handles.items() if processes[pid][0] not in active])
wait(10)
send(signal.SIGTERM, handles)
wait(2)
if handles:
    print("强制结束仍在运行的进程 " + ", ".join(map(str, handles.values())), flush=True)
    send(signal.SIGKILL, handles)
    wait(2)
if handles:
    print("未能停止进程 " + ", ".join(map(str, handles.values())), file=sys.stderr)
    sys.exit(1)
print("CityNav 仿真进程已停止。")
PY
