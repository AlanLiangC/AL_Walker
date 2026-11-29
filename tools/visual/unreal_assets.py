"""Convert shared USDZ storefront assets to loose USD files for Unreal's importer."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image
from pxr import Gf, Sdf, Usd, UsdShade, UsdUtils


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


def district_materials(stage, road_roughness, look):
    materials = stage.GetPrimAtPath("/World/Authored/_materials")
    if not materials:
        return
    pavement = look.get("pavingRoughness", min(.75, max(.25, road_roughness + .06)))
    for material in materials.GetChildren():
        shader = UsdShade.Shader.Get(stage, material.GetPath().AppendChild("Principled_BSDF"))
        if not shader or shader.GetIdAttr().Get() != "UsdPreviewSurface":
            continue
        name = material.GetName().lower()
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
        if look.get("practicalLumens") and name in ("lanternemissive", "emissive_streetlight"):
            emission = shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f)
            emission.DisconnectSource()
            emission.Set(Gf.Vec3f(6.5, 3.2, 1.05))


def adapt_stage(target, bundle, style, storefronts, district_look=None):
    stage = Usd.Stage.Open(str(target))
    for index, _ in enumerate(bundle["storefronts"]):
        source = storefronts[index % len(storefronts)]
        storefront = stage.OverridePrim(f"/World/Storefronts/B{index}")
        storefront.GetReferences().SetReferences([
            Sdf.Reference(os.path.relpath(source, target.parent), Sdf.Path("/Building"))
        ])
    if bundle.get("nativeDistrict"):
        district_materials(stage, style["wetRoadRoughness"], district_look or {})
    if not style["headlightIntensity"]:
        for name, color in (("Red", (110, .16, .10)), ("Green", (.12, 96, .54))):
            surface = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
            surface.GetInput("emissiveColor").Set(Gf.Vec3f(*color))
    stage.GetRootLayer().Save()
