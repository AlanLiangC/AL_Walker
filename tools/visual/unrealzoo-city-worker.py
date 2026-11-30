"""Serve UnrealZoo 3.1.1 city captures over CityNav's standard photo-worker protocol."""
import json
import os
from pathlib import Path
import signal
import sys

from unrealzoo_city import DEFAULT_UNREALZOO_ROOT, UnrealZooCity


def reply(meta, data=b""):
    sys.stdout.buffer.write(("CITYNAV " + json.dumps(meta, separators=(",", ":")) + "\n").encode())
    if data:
        sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    root = Path(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] else DEFAULT_UNREALZOO_ROOT
    gpu = os.environ.get("CITYNAV_UNREALZOO_GPU", os.environ.get("CUDA_VISIBLE_DEVICES", "1")).split(",")[0]
    port = int(os.environ.get("CITYNAV_UNREALZOO_PORT", "9012"))
    map_name = os.environ.get("CITYNAV_UNREALZOO_MAP", "DowntownWest")

    city = UnrealZooCity(root=root, gpu=gpu, port=port, map_name=map_name)
    try:
        reply({"ready": True, "backend": "city-unrealzoo", "map": city.server.active_map})
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            job = json.loads(line)
            try:
                meta, data = city.capture(job["state"])
                reply({**meta, "id": job["id"], "bytes": len(data)}, data)
            except Exception as error:
                reply({"id": job["id"], "error": str(error)})
    finally:
        city.close()


if __name__ == "__main__":
    main()
