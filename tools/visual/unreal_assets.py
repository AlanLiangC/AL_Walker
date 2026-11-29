"""Adapt shared USD assets and textures for the native Unreal sensor renderer."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, UsdUtils


def unpack_asset(source, cache):
    cache.mkdir(parents=True, exist_ok=True)
    fingerprint = sha256(source.read_bytes()).hexdigest()[:16]
    root = cache / fingerprint
    model = root / "storefront.usda"
    if model.is_file():
        return model
    with TemporaryDirectory(dir=cache) as temporary:
        directory = Path(temporary) / "asset"
        directory.mkdir()
        with ZipFile(source) as package:
            entries = package.infolist()
            for info in entries:
                name = Path(info.filename)
                if name.is_absolute() or ".." in name.parts:
                    raise ValueError(f"Invalid USDZ entry: {name}")
                if info.is_dir():
                    continue
                target = directory / name
                target.parent.mkdir(parents=True, exist_ok=True)
                data = package.read(info)
                if target.suffix.lower() == ".dds":
                    with Image.open(BytesIO(data)) as image:
                        image.save(target.with_suffix(".png"))
                else:
                    target.write_bytes(data)
            original = directory / entries[0].filename
        layer = Sdf.Layer.FindOrOpen(str(original))
        if layer is None:
            raise ValueError(f"Unable to open USDZ root from {source}")
        UsdUtils.ModifyAssetPaths(layer, lambda v: str(Path(v).with_suffix(".png"))
                                 if v.lower().endswith(".dds") else v)
        layer.Export(str(directory / model.name))
        original.unlink()
        try:
            os.rename(directory, root)
        except OSError:
            if not model.is_file():
                raise
    return model


def decode_district_textures(stage, cache):
    """UE's texture factory rejects the BC3/BC5 DDS maps left in this USD."""
    cache.mkdir(parents=True, exist_ok=True)
    for prim in Usd.PrimRange(stage.GetPrimAtPath("/World/Authored")):
        if not prim.IsA(UsdShade.Shader):
            continue
        shader = UsdShade.Shader(prim)
        if shader.GetIdAttr().Get() != "UsdUVTexture":
            continue
        file = shader.GetInput("file")
        asset = file.Get() if file else None
        if not asset or not asset.path.lower().endswith(".dds"):
            continue
        source = Path(asset.resolvedPath)
        data = source.read_bytes()
        target = cache / (sha256(data).hexdigest()[:24] + ".png")
        if not target.is_file():
            with Image.open(BytesIO(data)) as image:
                image.save(target)
        file.Set(Sdf.AssetPath(os.path.relpath(target, Path(stage.GetRootLayer().realPath).parent)))


def district_materials(stage, road_roughness, look):
    materials = stage.GetPrimAtPath("/World/Authored/_materials")
    if not materials:
        return []
    profiles, foliage = [], set()
    details = Path(__file__).resolve().parents[2] / "assets/visual/street-kit/bistro/details"
    manifest = json.loads((details / "manifest.json").read_text()) if (details / "manifest.json").is_file() else {}
    appearance = details.parent / "appearance"
    authored = json.loads((appearance / "manifest.json").read_text()) if (appearance / "manifest.json").is_file() else {}
    wet = max(0.0, min(1.0, (.68 - road_roughness) / .55))
    roughness_map = Path(__file__).resolve().parents[2] / "assets/visual/street-kit/surfaces/worn_asphalt_rough.jpg"
    pavement = look.get("pavingRoughness", min(.75, max(.25, road_roughness + .06)))
    for material in materials.GetChildren():
        shader = UsdShade.Shader.Get(stage, material.GetPath().AppendChild("Principled_BSDF"))
        if not shader or shader.GetIdAttr().Get() != "UsdPreviewSurface":
            continue
        name = material.GetName().lower()
        maps = {channel: details / filename for channel, filename in manifest.get(name, {}).items()}
        maps.update({channel: appearance / filename for channel, filename in authored.get(name, {}).items()})
        for channel, filename in maps.items():
            connection = shader.GetInput(channel).GetConnectedSource()
            if connection:
                texture = UsdShade.Shader(connection[0].GetPrim())
                texture.GetInput("file").Set(Sdf.AssetPath(os.path.relpath(
                    filename, Path(stage.GetRootLayer().realPath).parent)))
        metal = 0.0
        if name == "master_black_metal" and "blackPaintRoughness" in look:
            roughness = look["blackPaintRoughness"]
            if albedo := look.get("blackPaintAlbedo"):
                color = shader.GetInput("diffuseColor")
                color.DisconnectSource()
                color.Set(Gf.Vec3f(*albedo))
        elif any(word in name for word in ("metal", "bronze", "manhole", "chains", "bollards")):
            metal, roughness = .72, .46
        elif name.startswith("pavement_"):
            roughness = look.get("curbRoughness", .68) if "curb" in name else pavement
        elif "glass" in name:
            roughness = .42 if "frosted" in name else .18
        elif any(word in name for word in ("foliage", "fabric", "curtain", "brick", "concrete", "plaster")):
            roughness = .77
        elif "wood" in name:
            roughness = .48 if "painted" in name or "polished" in name else .66
        else:
            roughness = .48
        shader.GetInput("metallic").Set(metal)
        shader.GetInput("roughness").Set(roughness)
        if name in authored and not name.startswith("pavement_"):
            profiles.append({"path": str(material.GetPath()), "kind": "texture-only"})
        if name.startswith("foliage_") and "doublesided" in name:
            color = shader.GetInput("diffuseColor").GetConnectedSource()
            if color:
                texture = UsdShade.Shader(color[0].GetPrim())
                shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(
                    texture.CreateOutput("a", Sdf.ValueTypeNames.Float))
                shader.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(.4)
                foliage.add(material.GetPath())
                profiles.append({"path": str(material.GetPath()), "kind": "foliage",
                                 "tint": look.get("foliageTint", [.65, .82, .60])})
        elif name.startswith("pavement_") and "manhole" not in name:
            # Native UE master reuses authored albedo and normals, adding one
            # shared world-space roughness sample rather than another render pass.
            variation = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("CityNavRoughness"))
            variation.CreateIdAttr("UsdUVTexture")
            variation.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(
                os.path.relpath(roughness_map, Path(stage.GetRootLayer().realPath).parent)))
            variation.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("raw")
            color = shader.GetInput("diffuseColor").GetConnectedSource()
            if color:
                st = UsdShade.Shader(color[0].GetPrim()).GetInput("st").GetConnectedSource()
                if st:
                    variation.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(st[0], st[1])
            shader.GetInput("roughness").ConnectToSource(variation.CreateOutput("r", Sdf.ValueTypeNames.Float))
            curb = "curb" in name
            center = look.get("curbRoughness", .68 * (1-wet) + .18 * wet) if curb else pavement
            profiles.append({"path": str(material.GetPath()), "kind": "paving",
                             "tint": look.get("curbTint" if curb else "pavingTint",
                                              [1, 1, 1] if curb or name in authored else [.72, .77, .82]),
                             "roughnessLow": max(.025, center - .06),
                             "roughnessHigh": min(.95, center + .10)})
        if look.get("practicalLumens") and name in ("lanternemissive", "emissive_streetlight"):
            emission = shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f)
            emission.DisconnectSource()
            emission.Set(Gf.Vec3f(6.5, 3.2, 1.05))
    for prim in Usd.PrimRange(stage.GetPrimAtPath("/World/Authored")):
        if prim.IsA(UsdGeom.Mesh):
            bound, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
            if bound and bound.GetPath() in foliage:
                UsdGeom.Mesh(prim).CreateDoubleSidedAttr(True)
    return profiles


def adapt_stage(target, bundle, style, storefronts, district_look=None, texture_cache=None):
    stage = Usd.Stage.Open(str(target))
    profiles = []
    if bundle.get("districtDesign"):
        profiles.extend({"path": "/UrbanMaterials/" + name, "kind": "texture-only"}
                        for name in ("Brick", "Plaster", "Signs"))
        profiles.append({"path": "/UrbanMaterials/Interior", "kind": "interior",
                         "emission": 2.0 if style["headlightIntensity"] else 20.0})
    people = Path(__file__).resolve().parents[2] / "assets/visual/people/manifest.json"
    street_manifest = json.loads((people.parents[1] / "street-kit/manifest.json").read_text())
    if people.is_file():
        avatars = json.loads(people.read_text())["avatars"]
        for variety in range(4):
            profiles.extend({"path": f"/Library/People{variety}/_materials/" + material, "kind": "texture-only"}
                            for material in avatars[variety % len(avatars)].get("materials", ()))
    for index, _ in enumerate(bundle["storefronts"]):
        source = storefronts[index % len(storefronts)]
        storefront = stage.OverridePrim(f"/World/Storefronts/B{index}")
        storefront.GetReferences().SetReferences([
            Sdf.Reference(os.path.relpath(source, target.parent), Sdf.Path("/Building"))
        ])
    if bundle.get("nativeDistrict"):
        if texture_cache is not None:
            decode_district_textures(stage, texture_cache)
        profiles.extend(district_materials(stage, style["wetRoadRoughness"], district_look or {}))
    if bundle.get("streetAssets") and not style.get("snowCoat"):
        wet = max(0.0, min(1.0, (.68 - style["wetRoadRoughness"]) / .55))
        center = .72 * (1 - wet) + .16 * wet
        for surface in (2, 28):
            profiles.append({"path": f"/Materials/Surface_{surface}", "kind": "paving", "tint": [1, 1, 1],
                             "roughnessLow": max(.04, center - .08), "roughnessHigh": min(.92, center + .12)})
    elif bundle.get("streetAssets"):
        for surface, coverage in ((1, .48), (2, .72), (3, 1), (28, .72)):
            profiles.append({"path": f"/Materials/Surface_{surface}", "kind": "snow", "tint": [1, 1, 1],
                             "snowWeight": style["snowCoat"] * coverage})
    for index, item in enumerate(bundle.get("streetAssets", ())):
        root = f"/World/StreetAssets/A{index}/_materials/"
        if item["asset"] in ("apartments", "corner-apartments", "rowhouses"):
            profiles.append({"path": root + "modular_urban_apartments_facade_plaster",
                             "kind": "facade", "tint": [1, 1, 1]})
            profiles.append({"path": root + "modular_urban_apartments_facade_glass",
                             "kind": "glass", "tint": [1, 1, 1]})
        elif item["asset"] == "tree":
            profiles.append({"path": root + street_manifest['tree'].get('leafMaterial', 'tree_small_02_leaves'), "kind": "foliage",
                             "tint": [.84, .96, .80], "luminanceMask": 1})
    for name, metallic, roughness in (("Surface_16", 0, .22), ("Surface_25", 0, .085), ("Surface_27", 1, .18)):
        shader = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
        shader.GetInput("metallic").Set(metallic)
        shader.GetInput("roughness").Set(roughness)
        if name == "Surface_16":
            shader.CreateInput("clearcoat", Sdf.ValueTypeNames.Float).Set(.65)
            shader.CreateInput("clearcoatRoughness", Sdf.ValueTypeNames.Float).Set(.12)
    if not style["headlightIntensity"]:
        for name, color in (("Red", (110, .16, .10)), ("Green", (.12, 96, .54))):
            surface = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
            surface.GetInput("emissiveColor").Set(Gf.Vec3f(*color))
    stage.GetRootLayer().Save()
    return profiles
