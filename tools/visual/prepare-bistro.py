"""Extract a street corner building from the CC BY 4.0 ORCA Bistro exterior."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import struct
import time

import requests


URL = ("https://media.githubusercontent.com/media/yamayuski/babylon-lumberyard-bistro/"
       "96b9ea240f779c99f475d928e6037e60e7c4692b/Bistro_v5_2/BistroExterior.glb")
CORNER = ("paris_building_01_main", "paris_building_01_bottom", "paris_building_01_balcony")


def read_range(start, length):
    end = start + length - 1
    for attempt in range(4):
        try:
            with requests.get(URL, headers={"Range":f"bytes={start}-{end}"}, timeout=(15,90), stream=True) as res:
                res.raise_for_status()
                if res.status_code != 206 or not res.headers.get("Content-Range", "").startswith(f"bytes {start}-{end}/"):
                    raise RuntimeError("Unexpected GLB range response")
                return res.content
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def material_textures(value):
    for key, item in value.items():
        if isinstance(item, dict):
            if key.endswith("Texture") and "index" in item:
                yield item
            yield from material_textures(item)


def selected_nodes(nodes, names):
    chosen = {i for i, node in enumerate(nodes) if "mesh" in node and
              any(name in node.get("name", "").lower() for name in names)}
    parents = {child:index for index, node in enumerate(nodes) for child in node.get("children", [])}
    for i in tuple(chosen):
        while i in parents:
            i = parents[i]
            chosen.add(i)
    if not chosen:
        raise ValueError(f"No matching geometry for {names}")
    return chosen


def subset(source, offset, names, root):
    nodes = selected_nodes(source["nodes"], names)
    meshes = {source["nodes"][i]["mesh"] for i in nodes if "mesh" in source["nodes"][i]}
    primitives = [p for i in meshes for p in source["meshes"][i]["primitives"]]
    accessors = {a for p in primitives for a in (*p["attributes"].values(), p["indices"])}
    materials = {p["material"] for p in primitives}
    textures = {t["index"] for i in materials for t in material_textures(source["materials"][i])}
    images = {source["textures"][i]["source"] for i in textures}
    samplers = {source["textures"][i]["sampler"] for i in textures if "sampler" in source["textures"][i]}
    views = {source["images"][i]["bufferView"] for i in images}
    views.update(source["accessors"][i]["bufferView"] for i in accessors if "bufferView" in source["accessors"][i])
    views.update(p["extensions"]["KHR_draco_mesh_compression"]["bufferView"] for p in primitives
                 if "KHR_draco_mesh_compression" in p.get("extensions", {}))
    tables = {"nodes":nodes, "meshes":meshes, "accessors":accessors, "materials":materials,
              "textures":textures, "images":images, "samplers":samplers, "bufferViews":views}
    indices = {table:{old:new for new, old in enumerate(sorted(keep))} for table,keep in tables.items()}
    out = {table:[copy.deepcopy(source[table][i]) for i in sorted(keep)] for table,keep in tables.items() if keep}
    out["asset"] = source["asset"]
    out["scene"] = 0
    out["scenes"] = [{"nodes":[indices["nodes"][i] for i in source["scenes"][0]["nodes"] if i in nodes]}]
    out["extensionsUsed"] = ["KHR_draco_mesh_compression"]
    out["extensionsRequired"] = out["extensionsUsed"]
    for node in out["nodes"]:
        if "children" in node:
            node["children"] = [indices["nodes"][i] for i in node["children"] if i in nodes]
        if "mesh" in node:
            node["mesh"] = indices["meshes"][node["mesh"]]
        node.pop("extensions", None)
    for mesh in out["meshes"]:
        for p in mesh["primitives"]:
            p["attributes"] = {k:indices["accessors"][i] for k,i in p["attributes"].items()}
            p["indices"] = indices["accessors"][p["indices"]]
            p["material"] = indices["materials"][p["material"]]
            draco = p.get("extensions", {}).get("KHR_draco_mesh_compression")
            if draco:
                draco["bufferView"] = indices["bufferViews"][draco["bufferView"]]
    for value in [*out["accessors"], *out["images"]]:
        if "bufferView" in value:
            value["bufferView"] = indices["bufferViews"][value["bufferView"]]
    for texture in out["textures"]:
        texture["source"] = indices["images"][texture["source"]]
        if "sampler" in texture:
            texture["sampler"] = indices["samplers"][texture["sampler"]]
    for material in out["materials"]:
        for texture in material_textures(material):
            texture["index"] = indices["textures"][texture["index"]]
    root.mkdir(parents=True, exist_ok=True)
    views = out["bufferViews"]
    with ThreadPoolExecutor(16) as pool, (root / "building.bin").open("wb") as file:
        offsets = [(offset+view.get("byteOffset", 0),view["byteLength"]) for view in views]
        blobs = pool.map(lambda span: read_range(*span), offsets)
        for view, data in zip(views, blobs, strict=True):
            assert len(data) == view["byteLength"]
            view["byteOffset"] = file.tell()
            file.write(data)
            file.write(bytes(-len(data) % 4))
        out["buffers"] = [{"byteLength":file.tell(), "uri":"building.bin"}]
    (root / "building.gltf").write_text(json.dumps(out, separators=(",", ":")))
    print(root.name, len(nodes), len(meshes), out["buffers"][0]["byteLength"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    magic, version, _, json_size, kind = struct.unpack("<4sIII4s", read_range(0, 20))
    if (magic, version, kind) != (b"glTF", 2, b"JSON"):
        raise ValueError("Expected a glTF 2.0 binary")
    model = json.loads(read_range(20, json_size))
    subset(model, 28+json_size, CORNER, args.directory)
