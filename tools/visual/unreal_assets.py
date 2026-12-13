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
    effective_look = style.get("effectiveLook", "daylight")
    wet = float(style.get("wetness", max(0.0, min(1.0, (.68 - style["wetRoadRoughness"]) / .55))))
    puddle = float(style.get("puddleCoverage", 0.55 if wet > 0.3 else 0.0))
    rain_int = float(style.get("rainIntensity", 0.0))
    snow_coat = float(style.get("snowCoat", 0.0))
    is_night = bool(style.get("headlightIntensity"))
    is_dusk = effective_look in ("blue-hour", "golden-hour")

    # Calibrated emission values matched to camera EV100 (daylight ISO 320 vs night ISO 1600)
    if effective_look in ("rainy-night", "dry-night"):
        interior_emit = 1.55
        window_glow = 4.20
        lamp_glow = 36.0
    elif effective_look == "blue-hour":
        interior_emit = 1.65
        window_glow = 3.40
        lamp_glow = 26.0
    elif effective_look == "golden-hour":
        interior_emit = 7.5
        window_glow = 1.2
        lamp_glow = 2.0
    elif effective_look in ("overcast", "after-rain", "morning-mist", "light-snow"):
        interior_emit = 9.5
        window_glow = 0.0
        lamp_glow = 0.0
    else:
        interior_emit = 12.0
        window_glow = 0.0
        lamp_glow = 0.0

    if bundle.get("districtDesign"):
        wall_specs = (
            ("Brick",      [1.00, 0.94, 0.90], 0.84, 0.0),
            ("BrickRed",   [0.74, 0.36, 0.24], 0.82, 0.0),
            ("Concrete",   [0.92, 0.92, 0.91], 0.84, 0.0),
            ("Plaster",    [1.00, 0.97, 0.92], 0.82, 0.0),
            ("Stone",      [0.96, 0.93, 0.88], 0.78, 0.0),
            ("Corrugated", [0.82, 0.86, 0.90], 0.54, 0.42),
            ("RoofSlate",  [0.09, 0.11, 0.15], 0.64, 0.08),
            ("Trim",       [0.98, 0.96, 0.91], 0.74, 0.0),
        )
        for name, tint, rough, metal in wall_specs:
            profiles.append({
                "path": "/UrbanMaterials/" + name,
                "kind": "urban-wall",
                "tint": tint,
                "roughness": rough,
                "metallic": metal,
                "wetness": wet,
                "snowWeight": snow_coat,
            })
        profiles.append({"path": "/UrbanMaterials/Signs", "kind": "interior",
                         "emission": 4.2 if is_night else 5.4})
        profiles.append({"path": "/UrbanMaterials/Interior", "kind": "interior", "emission": interior_emit})
        profiles.append({
            "path": "/UrbanMaterials/Glass", "kind": "glass",
            "tint": [0.032, 0.048, 0.062], "nightGlow": window_glow, "officeMode": 0.0, "roughness": 0.055,
        })
        profiles.append({
            "path": "/UrbanMaterials/GlassOffice", "kind": "glass",
            "tint": [0.042, 0.072, 0.098], "nightGlow": window_glow * 1.15, "officeMode": 1.0, "roughness": 0.042,
        })
        profiles.append({
            "path": "/UrbanMaterials/GlassLit", "kind": "glass",
            "tint": [0.055, 0.050, 0.040], "nightGlow": max(window_glow, 1.8 if is_dusk or is_night else 0.0),
            "officeMode": 0.0, "roughness": 0.065,
        })
        # Adjust ShopCove emissive intensity cleanly for day vs night EV
        cove = UsdShade.Shader.Get(stage, "/UrbanMaterials/ShopCove/Surface")
        if cove:
            cove_em = cove.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f)
            if is_night:
                cove_em.Set(Gf.Vec3f(3.8, 2.5, 1.15))
            elif effective_look == "blue-hour":
                cove_em.Set(Gf.Vec3f(5.0, 3.2, 1.4))
            else:
                cove_em.Set(Gf.Vec3f(14.0, 10.5, 6.0))

    people = Path(__file__).resolve().parents[2] / "assets/visual/people/manifest.json"
    street_manifest = json.loads((people.parents[1] / "street-kit/manifest.json").read_text())
    if people.is_file():
        avatars = json.loads(people.read_text())["avatars"]
        for variety in bundle.get("activeAvatars", range(len(avatars))):
            profiles.extend({"path": f"/Library/People{variety}/_materials/" + material, "kind": "texture-only"}
                            for material in avatars[variety].get("materials", ()))
    if bundle.get("hasRider"):
        for material in stage.GetPrimAtPath("/Library/Rider/_materials").GetChildren():
            if not material.GetName().startswith("Cyclist"):
                profiles.append({"path": str(material.GetPath()), "kind": "texture-only"})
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
    if bundle.get("streetAssets"):
        # Unified physical ground/paving/grass/water shaders across ALL synthetic layouts!
        # Surface_1 (asphalt), Surface_2 (sidewalk pavers), Surface_28 (brick street), Surface_4 (curbs/concrete)
        ground_specs = (
            (1,  [0.88, 0.90, 0.93], 0.56, 0.84, 0.52, 1.00),  # asphalt road: deepest puddles, lighter snow (traffic tracks)
            (2,  [1.00, 1.00, 0.99], 0.52, 0.80, 0.72, 0.78),  # concrete sidewalk pavers
            (28, [0.98, 0.96, 0.94], 0.54, 0.82, 0.72, 0.72),  # brick paving
            (4,  [0.95, 0.94, 0.92], 0.62, 0.86, 0.68, 0.35),  # curbs / concrete slabs
        )
        for surface, tint, r_lo, r_hi, snow_mul, pud_mul in ground_specs:
            profiles.append({
                "path": f"/Materials/Surface_{surface}",
                "kind": "paving",
                "tint": tint,
                "roughnessLow": r_lo,
                "roughnessHigh": r_hi,
                "wetness": wet,
                "puddleCoverage": puddle * pud_mul,
                "rainIntensity": rain_int,
                "snowWeight": snow_coat * snow_mul,
            })
        profiles.append({
            "path": "/Materials/Surface_3",
            "kind": "grass",
            "tint": [1, 1, 1],
            "wetness": wet,
            "snowWeight": min(1.0, snow_coat * 1.15),
        })
        profiles.append({
            "path": "/Materials/Surface_12",
            "kind": "water",
        })
    for index, item in enumerate(bundle.get("streetAssets", ())):
        root = f"/World/StreetAssets/A{index}/_materials/"
        if item["asset"] in ("apartments", "corner-apartments", "rowhouses"):
            profiles.append({"path": root + "modular_urban_apartments_facade_plaster",
                             "kind": "facade", "tint": [1, 1, 1]})
            profiles.append({"path": root + "modular_urban_apartments_facade_glass",
                             "kind": "glass", "tint": [0.04, 0.06, 0.075], "nightGlow": window_glow})
        elif item["asset"] in ("tree", "treeStreet"):
            profiles.append({"path": root + street_manifest["tree"].get("leafMaterial", "island_tree_01_leaves"),
                             "kind": "foliage", "tint": [.84, .96, .80], "luminanceMask": 1, "snowWeight": snow_coat})
        elif item["asset"] in ("tree2", "treeStreet2", "grove"):
            profiles.append({"path": root + street_manifest.get("tree2", {}).get("leafMaterial", "island_tree_02_leaves"),
                             "kind": "foliage", "tint": [.78, .94, .76], "luminanceMask": 1, "snowWeight": snow_coat})
        elif item["asset"] == "fern":
            profiles.append({"path": root + "fern_02", "kind": "foliage",
                             "tint": [.76, .94, .72], "luminanceMask": 0, "snowWeight": snow_coat})
        elif item["asset"] == "lamp":
            profiles.append({"path": root + "StreetlampEmissive", "kind": "lamp-glow", "glow": lamp_glow})
        elif item["asset"] == "bus_shelter":
            profiles.append({"path": root + "ShelterAd", "kind": "lamp-glow",
                             "glow": 2.4 if is_night else (1.8 if is_dusk else 0.5)})
        elif item["asset"] == "kiosk":
            profiles.append({"path": root + "KioskGlow", "kind": "lamp-glow",
                             "glow": 4.0 if is_night else (2.5 if is_dusk else 0.8)})
        elif item["asset"] == "barricade":
            profiles.append({"path": root + "HazardBeacon", "kind": "lamp-glow",
                             "glow": 14.0 if (is_night or is_dusk or rain_int > 0.2) else 4.5})
    for name, metallic, roughness in (("Surface_16", 0.24, .14), ("Surface_17", 0.0, .68),
                                      ("Surface_25", 0.08, .04), ("Surface_27", 0.94, .14)):
        shader = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
        if shader:
            shader.GetInput("metallic").Set(metallic)
            shader.GetInput("roughness").Set(roughness)
            if name == "Surface_16":
                shader.CreateInput("clearcoat", Sdf.ValueTypeNames.Float).Set(.90)
                shader.CreateInput("clearcoatRoughness", Sdf.ValueTypeNames.Float).Set(.06)
    # Vehicle headlights & taillights: subtle crisp running lamps in daylight, bright glow at dusk/night/rain!
    hl_scale = 26.0 if is_night else (16.0 if is_dusk or rain_int > 0.2 else 2.2)
    tl_scale = 20.0 if is_night else (12.0 if is_dusk or rain_int > 0.2 else 2.8)
    for name, emit in (("VehicleHeadlight", (1.0 * hl_scale, 0.95 * hl_scale, 0.84 * hl_scale)),
                       ("VehicleTaillight", (1.0 * tl_scale, 0.05 * tl_scale, 0.03 * tl_scale))):
        surface = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
        if surface:
            surface.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emit))
    if not style["headlightIntensity"]:
        for name, color in (("Red", (110, .16, .10)), ("Green", (.12, 96, .54))):
            surface = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
            if surface:
                surface.GetInput("emissiveColor").Set(Gf.Vec3f(*color))
    else:
        for name, color in (("Red", (14.0, .08, .05)), ("Green", (.08, 12.0, .35))):
            surface = UsdShade.Shader.Get(stage, f"/Materials/{name}/Surface")
            if surface:
                surface.GetInput("emissiveColor").Set(Gf.Vec3f(*color))
    stage.GetRootLayer().Save()
    return profiles
