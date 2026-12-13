"""Validate real UE USD overrides, texture references and leaf masks without a GPU."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess

from pxr import Gf, Usd, UsdGeom, UsdShade

from rtx_catalog import Catalog
from unreal_assets import adapt_stage, unpack_asset


def check(output, runtime):
    root = Path(__file__).resolve().parents[2]
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    catalog = Catalog(runtime.resolve(), runpy.run_path(str(Path(__file__).with_name("rtx-stage.py"))))
    looks = json.loads((root / "assets/visual/ue-bistro-look.json").read_text())
    asset = root / "assets/visual/street-kit" / looks["asset"]
    fingerprint = sha256(asset.read_bytes()).hexdigest()
    states = runpy.run_path(str(Path(__file__).with_name("check-unreal-quality.py")))["STATES"]
    cases = json.loads(subprocess.check_output(
        ["node", "--input-type=module", "--eval", states, "0"], cwd=root, text=True))
    storefronts = [unpack_asset(root / "assets/visual" / name, output / "storefronts")
                  for name in catalog.base.get("storefronts", ())]
    canonical_poses = 0
    masked_people = 0
    people = root / 'assets/visual/people'
    roster = json.loads((people / 'manifest.json').read_text())['avatars']
    for record in roster:
        avatar = people / record['file']
        person = Usd.Stage.Open(str(avatar))
        for pose in range(record["poses"] + record.get("gestures", 0)):
            # The RTX pose anchor is overwritten when hiding/showing a pose;
            # forward conversion must survive on the mesh below that anchor.
            mesh = person.GetPrimAtPath(f'/Person/P{pose}/PersonMesh{pose}')
            direction = UsdGeom.Xformable(mesh).GetLocalTransformation().TransformDir(Gf.Vec3d(0,-1,0))
            assert direction[1] > .999 and abs(direction[0]) < .001, (avatar,pose,direction)
            canonical_poses += 1
        for prim in person.Traverse():
            if prim.IsA(UsdShade.Shader) and '_opacity/' in str(prim.GetPath()):
                surface = UsdShade.Shader(prim)
                if surface.GetIdAttr().Get() == 'UsdPreviewSurface':
                    assert surface.GetInput('opacityThreshold').Get() >= .39
                    masked_people += 1
    results = {}
    for case in cases:
        name = case["name"]
        if name not in ("day", "rain"):
            continue
        state = case["frames"][0]
        target = output / f"{name}.usdc"
        bundle, style = catalog.compose(target, state, animate_crowd=True)
        profiles = adapt_stage(target, bundle, style, storefronts,
                               looks["looks"][state["look"]], output / "decoded-textures")
        stage = Usd.Stage.Open(str(target))
        counts = Counter(nativeMaterialProfiles=len(profiles))
        counts['canonicalPedestrianPoses'] = canonical_poses
        counts['maskedPedestrianMaterials'] = masked_people
        if (root / "assets/visual/people/manifest.json").is_file():
            pinned = [profile for profile in profiles if profile["path"].startswith('/Library/People')]
            assert len(pinned) == sum(len(roster[idx]["materials"]) for idx in bundle["activeAvatars"])
            assert all(stage.GetPrimAtPath(p["path"]).IsActive() for p in pinned)
            counts['pedestrianMaterials'] = len(pinned)
        for prim in Usd.PrimRange(stage.GetPrimAtPath("/World/Authored")):
            if prim.IsA(UsdShade.Shader):
                shader = UsdShade.Shader(prim)
                if shader.GetIdAttr().Get() == "UsdUVTexture":
                    path = shader.GetInput("file").Get()
                    assert path and Path(path.resolvedPath).is_file(), str(prim.GetPath())
                    assert not path.path.lower().endswith(".dds"), path
                    counts["resolvedTextures"] += 1
            if prim.IsA(UsdGeom.Mesh):
                counts["doubleSidedMeshes"] += bool(UsdGeom.Mesh(prim).GetDoubleSidedAttr().Get())
        for profile in profiles:
            if profile["kind"] == "foliage":
                shader = UsdShade.Shader.Get(stage, profile["path"] + "/Principled_BSDF")
                assert shader.GetInput("opacity").HasConnectedSource()
                assert shader.GetInput("opacityThreshold").Get() > 0
                counts["maskedMaterials"] += 1
            elif profile["kind"] == "paving":
                assert .025 <= profile["roughnessLow"] < profile["roughnessHigh"] <= .95
        assert counts["maskedMaterials"] >= 6 and counts["doubleSidedMeshes"] > 0
        results[name] = dict(counts)
    assert sha256(asset.read_bytes()).hexdigest() == fingerprint, "Source district was modified"
    (output / "validation.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".eden/results/unreal-assets"))
    parser.add_argument("--runtime", type=Path, default=Path(".eden/junction"))
    args = parser.parse_args()
    check(args.output, args.runtime)
