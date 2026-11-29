"""Fetch CC0 scan sources for the rebuilt street district; record SHA256 hashes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

from importlib.machinery import SourceFileLoader

fetch = SourceFileLoader("street_fetch", str(Path(__file__).with_name("fetch-street-assets.py"))).load_module()
MODELS = ("island_tree_01", "exterior_aircon_unit")
SURFACES = ("brick_wall_10", "concrete_wall_008")


def prepare(source, target):
    jobs = []
    for name in MODELS:
        files = fetch.manifest(name)
        gltf = files["gltf"]["1k"]["gltf"]
        jobs.append((source / name / (name + "_1k.gltf"), gltf))
        jobs.extend((source / name / filename, info) for filename, info in gltf["include"].items())
    for name in SURFACES:
        files = fetch.manifest(name)
        for channel, key in (("diff", "Diffuse"), ("nor_gl", "nor_gl"), ("rough", "Rough")):
            jobs.append((target / "textures" / f"{name}_{channel}.jpg", files[key]["2k"]["jpg"]))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(fetch.download, jobs))
    target.mkdir(parents=True, exist_ok=True)
    (target / "sources.json").write_text(json.dumps({
        "license": "CC0-1.0", "source": "https://polyhaven.com",
        "assets": {name: "https://polyhaven.com/a/" + name for name in (*MODELS, *SURFACES)},
        "files": {str(path): sha256(path.read_bytes()).hexdigest() for path, _ in jobs},
    }, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(".eden/streets/source/urban"))
    parser.add_argument("--target", type=Path, default=Path("assets/visual/urban-kit"))
    args = parser.parse_args()
    prepare(args.source, args.target)
