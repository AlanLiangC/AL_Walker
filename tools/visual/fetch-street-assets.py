"""Download the pinned-resolution Poly Haven sources for the CityNav street assets."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests


MODELS = {
    "modular_urban_apartments_facade": "2k",
    "tree_small_02": "1k",
    "modular_street_seating": "1k",
    "metal_trash_can": "1k",
    "street_lamp_02": "1k",
    "potted_plant_02": "1k",
}
SURFACES = ("worn_asphalt", "concrete_pavement_02", "brick_pavement_04")
SKIES = ("overcast_soil_puresky",)


def session():
    client = requests.Session()
    client.trust_env = False
    client.headers["User-Agent"] = "CityNav-Assets/1.0"
    return client


def download(job):
    target, entry = job
    size = entry.get("size")
    if target.is_file() and (size is None or target.stat().st_size == size):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        try:
            with NamedTemporaryFile(dir=target.parent, delete=False) as staging:
                staging_path = Path(staging.name)
                with session() as client, client.get(entry["url"], stream=True, timeout=(12, 90)) as response:
                    response.raise_for_status()
                    digest = sha256()
                    for chunk in response.iter_content(1 << 20):
                        staging.write(chunk)
                        digest.update(chunk)
                    if size is not None and staging.tell() != size:
                        raise ValueError(f"{target.name} has unexpected content length")
            staging_path.chmod(0o644)
            staging_path.replace(target)
            print(target.name, digest.hexdigest(), flush=True)
            return
        except (ValueError, requests.RequestException):
            staging_path.unlink(missing_ok=True)
            if attempt == 2:
                raise


def manifest(asset):
    with session() as client:
        response = client.get(f"https://api.polyhaven.com/files/{asset}", timeout=20)
        response.raise_for_status()
        return response.json()


def collect(root):
    with ThreadPoolExecutor(8) as executor:
        names = (*MODELS, *SURFACES, *SKIES)
        files = dict(zip(names, executor.map(manifest, names), strict=True))
    for asset, quality in MODELS.items():
        source = files[asset]["gltf"][quality]["gltf"]
        yield root / asset / f"{asset}_{quality}.gltf", source
        for file, entry in source["include"].items():
            yield root / asset / file, entry
    for asset in SURFACES:
        for channel, source in (("diff", "Diffuse"), ("nor_gl", "nor_gl"), ("rough", "Rough")):
            yield root / "surfaces" / f"{asset}_{channel}.jpg", files[asset][source]["2k"]["jpg"]
    for asset in SKIES:
        yield root / "skies" / f"{asset}.hdr", files[asset]["hdri"]["2k"]["hdr"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_directory", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(download, collect(args.source_directory)))
