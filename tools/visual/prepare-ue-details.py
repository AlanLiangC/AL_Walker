"""Recover selected original 2K Bistro maps without re-exporting the district mesh."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import struct

from PIL import Image


MATERIALS = {"Pavement_Ground_Wet", "Pavement_Curbstones",
             "Pavement_Cobblestone_Wet_BLENDSHADER", "Pavement_Cobblestone_Small_BLENDSHADER",
             "MASTER_Concrete_Plaster"}


def prepare(source, output):
    output.mkdir(parents=True, exist_ok=True)
    manifest = {}
    with source.open("rb") as stream:
        magic, version, _ = struct.unpack("<III", stream.read(12))
        if magic != 0x46546C67 or version != 2:
            raise ValueError("Expected the original Bistro GLB")
        length, kind = struct.unpack("<II", stream.read(8))
        if kind != 0x4E4F534A:
            raise ValueError("Missing glTF JSON chunk")
        document = json.loads(stream.read(length))
        _, kind = struct.unpack("<II", stream.read(8))
        if kind != 0x004E4942:
            raise ValueError("Missing embedded Bistro textures")
        base = stream.tell()
        for material in document["materials"]:
            name = material["name"]
            if name not in MATERIALS:
                continue
            maps = {}
            for channel, info in (("diffuseColor", material["pbrMetallicRoughness"].get("baseColorTexture")),
                                  ("normal", material.get("normalTexture"))):
                if not info:
                    continue
                image = document["images"][document["textures"][info["index"]]["source"]]
                view = document["bufferViews"][image["bufferView"]]
                stream.seek(base + view.get("byteOffset", 0))
                with Image.open(BytesIO(stream.read(view["byteLength"]))) as texture:
                    target = output / f"{name}_{channel}.png"
                    texture.save(target)
                    maps[channel] = target.name
            manifest[name.lower()] = maps
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Recovered {sum(map(len, manifest.values()))} source maps in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, default=Path("assets/visual/street-kit/bistro/details"))
    args = parser.parse_args()
    prepare(args.source, args.output)
