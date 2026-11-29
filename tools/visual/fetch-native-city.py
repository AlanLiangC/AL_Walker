"""Fetch the official CARLA UE5 release with resumable, validated HTTP ranges."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import time
import urllib.request

URL = "https://downloads.carlasim.com/Linux/CARLA_1.0.tar.gz"
SOURCE = "https://github.com/carla-simulator/carla/releases/tag/1.0"
EXPECTED_SHA256 = "01581e8c6ef48b10094ed564129c74028ba65c10f7cd048da78d8e022881be0c"
MAPS_URL = "https://downloads.carlasim.com/Linux/AdditionalMaps_1.0.tar.gz"
MAPS_ETAG = '"fcb25bb31fc681f520bd276b809aa89c-815"'
MAPS_BYTES = 6830970279
MAPS_SHA256 = '5ecf56da4652c664aa9fc2a0bdd21ee0bcb931a84d4f7175559af36234ae55a4'
CHUNK = 64 << 20


def request(url, **headers):
    return urllib.request.Request(url, headers={"User-Agent": "curl/8.5.0", **headers})


def fetch(root, workers, additional_maps=False):
    root.mkdir(parents=True, exist_ok=True)
    url = MAPS_URL if additional_maps else URL
    archive = root / url.rsplit('/', 1)[-1]
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "curl/8.5.0"}), timeout=30) as r:
        size = int(r.headers["Content-Length"])
        etag = r.headers.get("ETag")
    if additional_maps and (size != MAPS_BYTES or etag != MAPS_ETAG):
        raise ValueError("AdditionalMaps differs from the audited CARLA 1.0 distribution")
    parts = root / ("additional-map-parts" if additional_maps else "download-parts")
    parts.mkdir(exist_ok=True)
    if archive.exists() and archive.stat().st_size != size:
        prefix = archive.with_name(archive.name + '.prefix')
        archive.replace(prefix)
        with prefix.open("rb") as stream:
            index = 0
            while data := stream.read(CHUNK):
                if len(data) != min(CHUNK, size-index*CHUNK):
                    break
                (parts / f"{index:04d}").write_bytes(data)
                index += 1
    count = (size+CHUNK-1)//CHUNK

    def part(index):
        target = parts / f"{index:04d}"
        start, end = index*CHUNK, min(size, (index+1)*CHUNK)-1
        if target.exists() and target.stat().st_size == end-start+1:
            return index
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request(url, Range=f"bytes={start}-{end}"), timeout=120) as r:
                    expected = f"bytes {start}-{end}/{size}"
                    if r.status != 206 or r.headers.get("Content-Range") != expected:
                        raise ValueError(f"Unexpected range response: {r.status}, {r.headers.get('Content-Range')}")
                    pending = target.with_suffix(".part")
                    with pending.open("wb") as out:
                        shutil.copyfileobj(r, out, 1 << 20)
                if pending.stat().st_size != end-start+1:
                    raise ValueError("Incomplete range")
                pending.replace(target)
                return index
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(2**attempt)

    if not archive.exists():
        completed = 0
        with ThreadPoolExecutor(workers) as pool:
            for future in as_completed([pool.submit(part, i) for i in range(count)]):
                future.result()
                completed += 1
                if completed % 8 == 0 or completed == count:
                    print(json.dumps({"downloaded_parts": completed, "parts": count}), flush=True)
        pending = archive.with_suffix(".assembling")
        with pending.open("wb") as out:
            for i in range(count):
                with (parts / f"{i:04d}").open("rb") as stream:
                    shutil.copyfileobj(stream, out, 4 << 20)
        if pending.stat().st_size != size:
            raise ValueError("Archive size mismatch")
        pending.replace(archive)
    digest = sha256()
    with archive.open("rb") as stream:
        while data := stream.read(8 << 20):
            digest.update(data)
    if digest.hexdigest() != (MAPS_SHA256 if additional_maps else EXPECTED_SHA256):
        raise ValueError('Official archive differs from the audited CARLA 1.0 release hash')
    metadata = {"release": "1.0", "engine": "UE5.8", "url": url, "releaseSource": SOURCE,
                "bytes": size, "etag": etag, "sha256": digest.hexdigest(),
                "licenseNote": "MIT code; bundled content retains its own licenses. See release LICENSE and attribution files."}
    metadata_path = root / ("additional-maps-source.json" if additional_maps else "source.json")
    metadata_path.write_text(json.dumps(metadata, indent=2)+"\n")
    print(json.dumps(metadata), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(".eden/carla"))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--additional-maps", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.workers <= 16:
        parser.error("workers must be between 1 and 16")
    fetch(args.root, args.workers, args.additional_maps)
