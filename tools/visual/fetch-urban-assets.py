"""Fetch CC0 scan sources for the rebuilt street district; record SHA256 hashes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests

MODELS = ("island_tree_01", "island_tree_02", "exterior_aircon_unit", "fire_hydrant", "fern_02")
SURFACES = (
    "brick_wall_10",
    "brick_wall_02",
    "concrete_wall_008",
    "painted_plaster_wall",
    "sandstone_blocks_05",
    "corrugated_iron_02",
    "roof_slates_02",
    "leafy_grass",
)
SKIES = (
    "kloofendal_48d_partly_cloudy_puresky",
    "qwantani_noon_puresky",
    "kloofendal_overcast_puresky",
    "kloofendal_misty_morning_puresky",
    "belfast_sunset_puresky",
    "qwantani_dusk_2_puresky",
    "qwantani_night_puresky",
    "qwantani_moonrise_puresky",
    "snow_field_puresky",
)


def session():
    client = requests.Session()
    client.headers["User-Agent"] = "CityNav-Assets/2.0"
    return client


def manifest(asset):
    with session() as client:
        response = client.get(f"https://api.polyhaven.com/files/{asset}", timeout=25)
        response.raise_for_status()
        return response.json()


def download(job):
    target, entry = job
    size = entry.get("size")
    if target.is_file() and (size is None or target.stat().st_size == size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(4):
        staging_path = None
        try:
            with NamedTemporaryFile(dir=target.parent, delete=False) as staging:
                staging_path = Path(staging.name)
                with session() as client, client.get(entry["url"], stream=True, timeout=(15, 120)) as response:
                    response.raise_for_status()
                    digest = sha256()
                    for chunk in response.iter_content(1 << 20):
                        staging.write(chunk)
                        digest.update(chunk)
                    if size is not None and staging.tell() != size:
                        raise ValueError(f"{target.name} has unexpected content length")
            staging_path.chmod(0o644)
            staging_path.replace(target)
            print(target.name, digest.hexdigest()[:16], flush=True)
            return
        except (ValueError, requests.RequestException):
            if staging_path is not None:
                staging_path.unlink(missing_ok=True)
            if attempt == 3:
                raise


def pick_channel(files, keys):
    for key in keys:
        if key in files:
            block = files[key]
            for res in ("2k", "1k"):
                if res in block:
                    for ext in ("jpg", "png"):
                        if ext in block[res]:
                            return block[res][ext]
    raise KeyError(f"None of {keys} found in {list(files)}")


def prepare(source, target, skies_dir):
    all_names = (*MODELS, *SURFACES, *SKIES)
    with ThreadPoolExecutor(8) as pool:
        manifests = dict(zip(all_names, pool.map(manifest, all_names), strict=True))
    jobs = []
    for name in MODELS:
        gltf = manifests[name]["gltf"]["1k"]["gltf"]
        jobs.append((source / name / (name + "_1k.gltf"), gltf))
        jobs.extend((source / name / filename, info) for filename, info in gltf["include"].items())
    for name in SURFACES:
        files = manifests[name]
        jobs.append((target / "textures" / f"{name}_diff.jpg", pick_channel(files, ("Diffuse", "diff"))))
        jobs.append((target / "textures" / f"{name}_nor_gl.jpg", pick_channel(files, ("nor_gl", "Normal"))))
        jobs.append((target / "textures" / f"{name}_rough.jpg", pick_channel(files, ("Rough", "rough"))))
    for name in SKIES:
        jobs.append((skies_dir / f"{name}.hdr", manifests[name]["hdri"]["2k"]["hdr"]))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(download, jobs))
    target.mkdir(parents=True, exist_ok=True)
    (target / "sources.json").write_text(json.dumps({
        "license": "CC0-1.0", "source": "https://polyhaven.com",
        "assets": {name: "https://polyhaven.com/a/" + name for name in all_names},
        "files": {str(path): sha256(path.read_bytes()).hexdigest() for path, _ in jobs},
    }, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(".eden/streets/source/urban"))
    parser.add_argument("--target", type=Path, default=Path("assets/visual/urban-kit"))
    parser.add_argument("--skies", type=Path, default=Path("assets/visual/street-kit/skies"))
    args = parser.parse_args()
    prepare(args.source, args.target, args.skies)
