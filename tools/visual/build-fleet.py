"""Download and bake the three additional tevy vehicles in the pinned manifest."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import requests

ROOT = Path(__file__).resolve().parents[2]
FLEET = ROOT / "assets/visual/vehicles"

# Decode the compressed GLB in Node. The Blender exporter samples the base
# factors and maps painted/glazed parts to CityNav's shared material slots.
CONVERT = """
import { NodeIO } from '@gltf-transform/core';
import { ALL_EXTENSIONS, EXTMeshoptCompression } from '@gltf-transform/extensions';
import { MeshoptDecoder } from 'meshoptimizer';
await MeshoptDecoder.ready;
const io=new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({'meshopt.decoder':MeshoptDecoder});
const doc=await io.read(process.argv[1]);
doc.getRoot().listExtensionsUsed().find(ext=>ext instanceof EXTMeshoptCompression)?.dispose();
for (const owner of doc.getRoot().listMaterials()) {
  for (const type of ['Normal','Emissive','MetallicRoughness','Occlusion']) {
    if (owner['get'+type+'Texture']()?.getMimeType()==='image/ktx2') owner['set'+type+'Texture'](null);
  }
}
for (const tex of doc.getRoot().listTextures()) {
  if (tex.getMimeType()==='image/ktx2') tex.dispose();
}
doc.getRoot().listExtensionsUsed().find(ext=>ext.extensionName==='KHR_texture_basisu')?.dispose();
await io.write(process.argv[2],doc);
"""


def build(args):
    source = args.cache.resolve()
    source.mkdir(exist_ok=True, parents=True)
    for name, item in json.loads((FLEET / "sources.json").read_text()).items():
        glb = source / (name + ".glb")
        if not glb.exists() or sha256(glb.read_bytes()).hexdigest() != item["sha256"]:
            result = requests.get(item["url"], timeout=(12, 90))
            result.raise_for_status()
            if sha256(result.content).hexdigest() != item["sha256"]:
                raise ValueError(f"{name} source checksum changed")
            glb.write_bytes(result.content)
        raw = source / (name + "-decoded.glb")
        subprocess.run(
            ["node", "--input-type=module", "--eval", CONVERT, glb, raw],
            cwd=args.node_dir,
            check=True,
        )
        subprocess.run(
            [
                args.blender,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                Path(__file__).with_name("export-live-vehicle.py").resolve(),
                "--",
                raw,
                args.target / (name + ".f32.gz"),
                name,
                str(item["yawDegrees"]),
            ],
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache", type=Path, default=ROOT / ".eden/streets/source/tevy"
    )
    parser.add_argument("--target", type=Path, default=FLEET)
    parser.add_argument("--node-dir", type=Path, default=ROOT / ".eden/visual/node")
    parser.add_argument(
        "--blender",
        type=Path,
        default=ROOT / ".eden/visual/bin/blender-4.5.17-linux-x64/blender",
    )
    build(parser.parse_args())
