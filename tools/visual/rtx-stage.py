"""Build a portable OpenUSD stage from the CityNav scene manifest."""
import argparse
import gzip
import json
import os
from pathlib import Path
import zlib

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, Vt
import urban_district


ASSETS = Path(__file__).resolve().parents[2] / "assets"
VISUAL = ASSETS / "visual"
STREET_KIT = VISUAL / "street-kit"
WORLD = "/World"
CAMERA = WORLD + "/Robot/Camera"
RENDER_PRODUCTS = {"city-rtx": "/Render/Live", "city-path": "/Render/Reference"}
COLOR_OUTPUT = "/Render/Color"
LIVE_DEPTH = "/Render/LiveDistance"
PATH_DEPTH = "/Render/PathDistance"
PATH_DEPTH_RANGE = 160
PARKED_Z = -100.0


def vector(value):
    x, y, z = value
    return (x, -z, y)


def srgb(rgb):
    rgb = np.clip(rgb, 0, 1)
    return np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)


def rows(path):
    return np.fromfile(path, dtype="<f4").reshape(-1, 3, 12)


def detailed_rows(path):
    return np.frombuffer(gzip.decompress(path.read_bytes()), dtype="<f4").reshape(-1, 3, 12)


def shader(stage, material, roughness, metallic=0, emission=None, opacity=None):
    surface = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("Surface"))
    surface.CreateIdAttr("UsdPreviewSurface")
    surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    surface.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    if emission is not None:
        surface.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emission))
    if opacity is not None:
        surface.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(opacity)
    material.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), "surface")
    surface.CreateOutput("surface", Sdf.ValueTypeNames.Token)
    return surface


def texture(stage, material, name, path, coordinates, normal=False):
    tex = UsdShade.Shader.Define(stage, material.GetPath().AppendChild(name))
    tex.CreateIdAttr("UsdUVTexture")
    tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
        Sdf.AssetPath(os.path.relpath(path, Path(stage.GetRootLayer().realPath).parent)))
    tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(coordinates)
    tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("raw" if normal else "sRGB")
    for axis in ("wrapS", "wrapT"):
        tex.CreateInput(axis, Sdf.ValueTypeNames.Token).Set("repeat")
    if normal:
        tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(1.4, 1.4, 2, 1))
        tex.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(-.7, -.7, -1, 0))
    return tex


def materials(stage, style, leaves):
    result = {}
    textures = {
        1: ("aerial_asphalt_01", "jpg", ""),
        2: ("concrete_pavers", "jpg", ""),
        3: ("grass_ground", "jpg", "_1k"),
        4: ("concrete_wall_006", "jpg", "_1k"),
        6: ("concrete_wall_006", "jpg", "_1k"),
    }
    street_surfaces = {1: "worn_asphalt", 2: "concrete_pavement_02", 28: "brick_pavement_04"}
    urban_grass = VISUAL / "urban-kit/textures/leafy_grass_diff.jpg"
    if style.get("streetKit"):
        textures.update({kind: (name, "jpg", "") for kind, name in street_surfaces.items()})
        if urban_grass.is_file():
            textures[3] = ("leafy_grass", "jpg", "")
    for kind in range(29):
        mat = UsdShade.Material.Define(stage, f"/Materials/Surface_{kind}")
        finish = {1:style["wetRoadRoughness"], 2:.52, 7:.36, 8:.16, 9:.3, 10:.32,
                  12:.04, 15:.25, 16:.24, 17:.64, 25:.12, 27:.28}
        metals = {8:.20, 9:.16, 10:.7, 16:.29, 25:.26, 27:.87}
        surface = shader(stage, mat, finish.get(kind, .68), metals.get(kind, 0),
                         (7.0, 5.2, 2.9) if kind == 15 else None)
        color = surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f)
        if kind in textures or kind == 11:
            coordinate = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("Coordinates"))
            coordinate.CreateIdAttr("UsdPrimvarReader_float2")
            coordinate.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
            st = coordinate.CreateOutput("result", Sdf.ValueTypeNames.Float2)
            if kind == 11:
                tex = texture(stage, mat, "Foliage", leaves, st)
                alpha = tex.CreateOutput("a", Sdf.ValueTypeNames.Float)
                surface.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(alpha)
                surface.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(.5)
            else:
                name, extension, suffix = textures[kind]
                if name in street_surfaces.values():
                    base = STREET_KIT / "surfaces"
                elif name == "leafy_grass":
                    base = VISUAL / "urban-kit/textures"
                else:
                    base = VISUAL
                tex = texture(stage, mat, "Albedo", base / f"{name}_diff{suffix}.{extension}", st)
                if kind == 1:
                    dry = style.get("dryRoadTint", 0)
                    tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(
                        Gf.Vec4f(.64 + dry, .66 + dry, .69 + dry, 1))
                elif kind == 4:
                    tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(.77, .66, .54, 1))
                bump = texture(stage, mat, "Normal", base / f"{name}_nor_gl{suffix}.{extension}", st, normal=True)
                surface.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(
                    bump.CreateOutput("rgb", Sdf.ValueTypeNames.Float3))
                if kind == 1:
                    rough = texture(stage, mat, "Wetness", base / f"{name}_rough{suffix}.{extension}", st)
                    rough.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("raw")
                    stretch = style["wetRoadRoughness"] * 1.36
                    rough.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(stretch, stretch, stretch, 1))
                    rough.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(.046, .046, .046, 0))
                    surface.GetInput("roughness").ConnectToSource(rough.CreateOutput("r", Sdf.ValueTypeNames.Float))
                elif (kind in street_surfaces or name == "leafy_grass") and style.get("streetKit"):
                    rough = texture(stage, mat, "Roughness", base / f"{name}_rough{suffix}.{extension}", st)
                    rough.GetInput("sourceColorSpace").Set("raw")
                    surface.GetInput("roughness").ConnectToSource(rough.CreateOutput("r", Sdf.ValueTypeNames.Float))
            color.ConnectToSource(tex.CreateOutput("rgb", Sdf.ValueTypeNames.Float3))
            if style.get("snowCoat") and kind in (1, 2, 3, 28):
                coat = style["snowCoat"] * {1:.48, 2:.72, 3:1, 28:.72}[kind]
                tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(
                    1-coat, 1-coat, 1-coat, 1))
                tex.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(
                    .82*coat, .88*coat, .92*coat, 0))
        else:
            reader = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("Color"))
            reader.CreateIdAttr("UsdPrimvarReader_float3")
            reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("displayColor")
            color.ConnectToSource(reader.CreateOutput("result", Sdf.ValueTypeNames.Float3))
        result[kind] = mat
    for name, color, emit in (
        ("VehicleHeadlight", (1.0, 0.96, 0.86), (1.6, 1.5, 1.3)),
        ("VehicleTaillight", (0.95, 0.06, 0.04), (1.8, 0.10, 0.06)),
    ):
        mat = UsdShade.Material.Define(stage, f"/Materials/{name}")
        sh = shader(stage, mat, 0.08, 0.0, emission=emit)
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        result[name] = mat
    return result


def meshes(stage, path, source, surface, generated=True, tint=None, jacket=None):
    prim = UsdGeom.Xform.Define(stage, path).GetPrim()
    slots = source[:, 0, 9].astype(int)
    for kind in np.unique(slots):
        values = source[slots == kind]
        if generated:
            values = values[:, (0, 2, 1)]
        values = values.reshape(-1, 12)
        points = values[:, [0, 2, 1]].copy()
        normals = values[:, [6, 8, 7]].copy()
        points[:, 1] *= -1
        normals[:, 1] *= -1
        rgb = srgb(values[:, 3:6]) if generated else values[:, 3:6] ** 2
        if kind == 16 and tint is not None:
            rgb[:] = tint
        if jacket is not None:
            fabric = (points[:, 2] > .89) & (points[:, 2] < 1.48) & (rgb[:, 2] > rgb[:, 0]*1.12)
            rgb[fabric] *= jacket
        mesh = UsdGeom.Mesh.Define(stage, f"{path}/M{kind}")
        mesh.CreateSubdivisionSchemeAttr("none")
        mesh.CreateDoubleSidedAttr(True)
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(points))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(values)//3, 3, np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.arange(len(values), dtype=np.int32)))
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(normals))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.vertex).Set(Vt.Vec3fArray.FromNumpy(rgb))
        if kind in (1, 2, 3, 4, 6, 11, 28):
            uv = values[:, 10:12].copy()
            if kind != 11:
                bearing = np.argmax(np.abs(normals), axis=1)
                for direction, dims in enumerate(((1, 2), (0, 2), (0, 1))):
                    mask = direction == bearing
                    uv[mask] = points[mask][:, dims] / {1:3.0, 2:3.2, 3:2.8, 4:2.4, 6:2.4, 28:3.0}[kind]
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(
                Vt.Vec2fArray.FromNumpy(uv))
        slot = {29: "VehicleHeadlight", 30: "VehicleTaillight"}.get(kind, kind)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(surface[slot])
    return prim


def reference(stage, path, prototype):
    prim = UsdGeom.Xform.Define(stage, path).GetPrim()
    prim.GetReferences().AddInternalReference(prototype)
    prim.SetInstanceable(True)


def storefronts(stage, manifest, style):
    assets = style.get("storefronts", [])
    if manifest.get("storefronts") and not assets:
        raise ValueError("Missing the prepared storefront asset list")
    root = Path(stage.GetRootLayer().realPath).parent
    checked = set()
    for i, item in enumerate(manifest.get("storefronts", [])):
        source = VISUAL / assets[i % len(assets)]
        if source not in checked:
            model = Usd.Stage.Open(str(source))
            prim = model.GetPrimAtPath("/Building")
            if not prim:
                raise ValueError(f"{source} must contain /Building")
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"]).ComputeWorldBound(prim).ComputeAlignedRange()
            if bounds.IsEmpty() or max(abs(v) for v in bounds.GetMin()) > 1e-5 or max(abs(v-1) for v in bounds.GetMax()) > 1e-5:
                raise ValueError(f"{source} must be normalized to the unit box")
            checked.add(source)
        building = UsdGeom.Xform.Define(stage, WORLD + f"/Storefronts/B{i}")
        building.GetPrim().GetReferences().AddReference(os.path.relpath(source, root), "/Building")
        building.GetPrim().SetInstanceable(True)
        building.AddTranslateOp().Set(Gf.Vec3d(item["x1"], -item["z2"], 0))
        building.AddScaleOp().Set(Gf.Vec3f(item["x2"]-item["x1"], item["z2"]-item["z1"], item["height"]))


def _vehicle_lamps(stage, path, kind, surface):
    """Append flush front headlight & rear taillight lenses contoured to the car/van fascia."""
    if kind == "car":
        # Twin round OEM-fitted headlight discs sitting flush in the E30 round bezels (|X|<=0.71)
        pts, norms, counts = [], [], []
        segs = 12
        for side in (-1, 1):
            for cx, cy, r in ((0.47, 1.878, 0.064), (0.63, 1.852, 0.064)):
                x0 = side * cx
                for k in range(segs):
                    a0 = 2.0 * np.pi * k / segs
                    a1 = 2.0 * np.pi * (k + 1) / segs
                    pts.append((x0, cy, 0.655))
                    pts.append((x0 + r * np.cos(a0), cy, 0.655 + r * np.sin(a0)))
                    pts.append((x0 + r * np.cos(a1), cy, 0.655 + r * np.sin(a1)))
                    norms.extend([(0.0, 1.0, 0.0)] * 3)
                    counts.append(3)
        hl = UsdGeom.Mesh.Define(stage, f"{path}/Headlights")
        hl.CreateSubdivisionSchemeAttr("none")
        hl.CreateDoubleSidedAttr(True)
        hl.CreatePointsAttr(Vt.Vec3fArray(pts))
        hl.CreateNormalsAttr(Vt.Vec3fArray(norms))
        hl.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        hl.CreateFaceVertexCountsAttr(Vt.IntArray(counts))
        hl.CreateFaceVertexIndicesAttr(Vt.IntArray(range(len(pts))))
        UsdShade.MaterialBindingAPI.Apply(hl.GetPrim()).Bind(surface["VehicleHeadlight"])
        quad_specs = (("Taillights", "VehicleTaillight", 0.42, 0.69, -1.930, -1.916, 0.64, 0.75, False),)
    else:
        # Van body at lamp height: |X|<=0.80, front fascia y~2.24..2.25, rear vertical lamps y~-2.292
        quad_specs = (
            ("Headlights", "VehicleHeadlight", 0.48, 0.74, 2.256, 2.238, 0.69, 0.81, True),
            ("Taillights", "VehicleTaillight", 0.63, 0.74, -2.298, -2.298, 0.76, 1.03, False),
        )
    for name, mat_key, x_in, x_out, y_in, y_out, z_lo, z_hi, front in quad_specs:
        pts, norms = [], []
        for side in (-1, 1):
            xi, xo = side * x_in, side * x_out
            if (side > 0) == front:
                quad = ((xi, y_in, z_lo), (xo, y_out, z_lo), (xo, y_out, z_hi), (xi, y_in, z_hi))
            else:
                quad = ((xo, y_out, z_lo), (xi, y_in, z_lo), (xi, y_in, z_hi), (xo, y_out, z_hi))
            pts.extend(quad)
            nx = side * (y_in - y_out) if front else side * (y_out - y_in)
            ny = (x_out - x_in) if front else -(x_out - x_in)
            ln = max(1e-6, float(np.hypot(nx, ny)))
            norms.extend([(nx / ln, ny / ln, 0.0)] * 4)
        mesh = UsdGeom.Mesh.Define(stage, f"{path}/{name}")
        mesh.CreateSubdivisionSchemeAttr("none")
        mesh.CreateDoubleSidedAttr(True)
        mesh.CreatePointsAttr(Vt.Vec3fArray(pts))
        mesh.CreateNormalsAttr(Vt.Vec3fArray(norms))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray([4, 4]))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(range(8)))
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(surface[mat_key])


def actor_prototypes(stage, manifest, source, surface):
    prototypes = {}
    model = {name: detailed_rows(VISUAL / "vehicles" / f"{name}.f32.gz") for name in ("car", "van")}
    # One model per paint swatch keeps the number of vehicle prototypes bounded.
    fleet = ["suv", "car", "hatchback", "family-sedan", "hatchback", "suv"]
    for name in set(fleet) - {"car"}:
        model[name] = detailed_rows(VISUAL / "vehicles" / f"{name}.f32.gz")
    car_index = 0
    cyclist_asset = VISUAL / "urban-kit/cyclist.usdc"
    walker = detailed_rows(VISUAL / "casual-walker.f32.gz").reshape(9, -1, 3, 12)
    people_path = VISUAL / "people/manifest.json"
    people = json.loads(people_path.read_text())["avatars"] if people_path.is_file() else []
    jackets = ((1,.78,.53), (.63,.79,1), (.77,1,.68), (.6,.57,.56))
    variety_count = len(people) if people else len(jackets)
    for variety in range(variety_count):
        jacket = jackets[variety % len(jackets)]
        if people:
            avatar = UsdGeom.Xform.Define(stage, f"/Library/People{variety}")
            path = VISUAL / "people" / people[variety]["file"]
            avatar.GetPrim().GetReferences().AddReference(
                os.path.relpath(path, Path(stage.GetRootLayer().realPath).parent), "/Person")
        for i in range(25 + (people[variety].get("gestures", 0) if people else 0)):
            if people:
                ref = UsdGeom.Xform.Define(stage, f"/Library/Walker{variety}_{i}")
                ref.GetPrim().GetReferences().AddInternalReference(f"/Library/People{variety}/P{i}")
            else:
                phase = 0 if i == 0 else 1+(i-1)/3
                a,b = int(phase),1+int(phase)%8
                pose = walker[a]*(1-phase%1)+walker[b]*(phase%1)
                meshes(stage, f"/Library/Walker{variety}_{i}", pose, surface, generated=False, jacket=jacket)
    prototypes["_walkerCount"] = variety_count
    root_dir = Path(stage.GetRootLayer().realPath).parent
    prototypes["_speakers"] = [i for i, row in enumerate(people) if row.get("gestures") == 12]
    rider = VISUAL / "people/commuter.usdc"
    if rider.is_file():
        ref = UsdGeom.Xform.Define(stage, "/Library/Rider")
        ref.GetPrim().GetReferences().AddReference(os.path.relpath(rider, root_dir), "/Person")
        prototypes["_rider"] = True
    for key, file in manifest["actors"].items():
        kind, color = key.split(":")
        if kind == "pedestrian":
            continue
        path = f"/Library/Actor{len(prototypes)}"
        if kind in model:
            paint = srgb(np.array([int(color[j:j+2], 16)/255 for j in (1, 3, 5)]))
            name = kind
            if kind == "car":
                name = fleet[car_index % len(fleet)]
                car_index += 1
            # Preserve the traffic palette in the clear coat but attenuate its
            # albedo under direct sun, particularly on large untextured panels.
            meshes(stage, path, model[name], surface, generated=False,
                   tint=paint * (.52 if name in ("suv","hatchback","family-sedan") else 1.0))
            if name in ("car", "van"):
                _vehicle_lamps(stage, path, kind, surface)
        elif kind == "bike" and cyclist_asset.is_file():
            ref = UsdGeom.Xform.Define(stage, path)
            ref.GetPrim().GetReferences().AddReference(os.path.relpath(cyclist_asset, root_dir), "/Actor")
        else:
            meshes(stage, path, rows(source / file), surface)
        prototypes[key] = path
    return prototypes


def actor_instances(stage, manifest, prototypes):
    walker_count = int(prototypes.get("_walkerCount", 4))
    animated = manifest.get("animateCrowd", False)
    used = set()
    cast = {}

    def place(path, prototype):
        reference(stage, path, prototype)
        used.add(prototype)

    for i, actor in enumerate(manifest["instances"]):
        path = f"{WORLD}/Actors/A{i}"
        anchor = UsdGeom.Xform.Define(stage, path)
        anchor.AddTransformOp().Set(Gf.Matrix4d().SetTranslate(Gf.Vec3d(0, 0, PARKED_Z)))
        if actor["mesh"].startswith("pedestrian:"):
            # Cycle through the cast without repeats within a conversation.
            h = zlib.crc32((manifest.get("sceneKey", "") + actor["id"]).encode()) % walker_count
            first, count = 0, 25
            speakers = prototypes.get("_speakers", ())
            if animated and speakers and "-chat-" in actor["id"]:
                group, _, member = actor["id"].rpartition("-")
                base = zlib.crc32((manifest["sceneKey"] + group).encode())
                participant = int(member) if member.isdecimal() else h
                h = speakers[(base + participant * 3) % len(speakers)]
                first, count = 25, 12
                actor["gestureOffset"] = (participant * 5 + base) % count
            cast.setdefault(h, set()).update(range(first, first + count))
            actor["poseCount"] = count
            for pose in range(count):
                place(f"{path}/P{pose}", f"/Library/Walker{h}_{first+pose}")
        elif animated and actor["mesh"].startswith("bike:") and prototypes.get("_rider"):
            actor["poseCount"] = 24
            for pose in range(24):
                place(f"{path}/P{pose}", f"/Library/Rider/P{pose}")
        else:
            place(f"{path}/Body", prototypes[actor["mesh"]])
    for i, veh in enumerate(manifest.get("parkedVehicles", ())):
        key = f"{veh['kind']}:{veh['color']}"
        proto = prototypes.get(key) or next((v for k, v in prototypes.items() if k.startswith(veh["kind"] + ":")), None)
        if not proto:
            continue
        anchor = UsdGeom.Xform.Define(stage, f"{WORLD}/Parked/V{i}")
        anchor.AddTranslateOp().Set(Gf.Vec3d(veh["x"], -veh["z"], veh.get("y", 0.0)))
        anchor.AddRotateZOp().Set(float(-veh.get("yaw", 0.0) * 180.0 / np.pi))
        place(f"{WORLD}/Parked/V{i}/Body", proto)

    if animated:
        # The catalog owns all variants. Override only the session layer so UE
        # never imports unused pose meshes, vehicles or their textures.
        manifest["activeAvatars"] = sorted(cast)
        manifest["hasRider"] = "/Library/Rider/P0" in used
        if manifest["hasRider"]:
            used.add("/Library/Rider")
        for h in cast:
            used.add(f"/Library/People{h}")
        unused = []
        for node in stage.GetPrimAtPath("/Library").GetChildren():
            if str(node.GetPath()) not in used:
                unused.append(node.GetPath())
            elif node.GetName().startswith("People"):
                poses = cast[int(node.GetName()[6:])]
                for child in node.GetChildren():
                    name = child.GetName()
                    if name.startswith("P") and name[1:].isdigit() and int(name[1:]) not in poses:
                        unused.append(child.GetPath())
        with Sdf.ChangeBlock():
            for path in unused:
                Sdf.CreatePrimInLayer(stage.GetRootLayer(), path).active = False


def lights(stage, manifest, style):
    sky = UsdLux.DomeLight.Define(stage, WORLD + "/Lights/Sky")
    sky.CreateColorAttr(Gf.Vec3f(*style["sky"]))
    sky.CreateIntensityAttr(style["skyIntensity"])
    sky.GetPrim().CreateAttribute("visibleInPrimaryRay", Sdf.ValueTypeNames.Bool).Set(False)
    horizon = UsdLux.DomeLight.Define(stage, WORLD + "/Lights/Horizon")
    horizon.CreateColorAttr(Gf.Vec3f(*style["sky"]))
    horizon.CreateIntensityAttr(style["horizonIntensity"])
    horizon.CreateDiffuseAttr(0)
    horizon.CreateSpecularAttr(0)
    if style.get("streetKit"):
        hdri_name = style.get("skyHdri")
        sky_image = (STREET_KIT / "skies" / hdri_name) if hdri_name and (STREET_KIT / "skies" / hdri_name).is_file() else (
            STREET_KIT / "skies/overcast_soil_puresky.hdr" if style.get("overcastSky") else VISUAL / "sky.hdr")
        sky_path = Sdf.AssetPath(os.path.relpath(sky_image, Path(stage.GetRootLayer().realPath).parent))
        for dome in (sky, horizon):
            dome.CreateTextureFileAttr(sky_path)
            dome.CreateTextureFormatAttr("latlong")
        horizon.CreateIntensityAttr(17.0 if style.get("overcastSky") else 24.0)
    if style.get("sunIntensity"):
        sun = UsdLux.DistantLight.Define(stage, WORLD + "/Lights/Sun")
        sun.CreateAngleAttr(style["sunAngle"])
        sun.CreateIntensityAttr(style["sunIntensity"])
        sun.CreateColorAttr(Gf.Vec3f(*style["sunColor"]))
        UsdGeom.Xformable(sun).AddRotateXYZOp().Set(Gf.Vec3f(*style["sunRotation"]))
    for i, (x, z, *mount) in enumerate(manifest["lamps"]):
        if not style["streetlightIntensity"]:
            break
        lamp = UsdLux.SphereLight.Define(stage, f"{WORLD}/Lights/Street{i}")
        lamp.CreateRadiusAttr(.14)
        lamp.CreateIntensityAttr(style["streetlightIntensity"])
        lamp.CreateColorAttr(Gf.Vec3f(*style["streetlightColor"]))
        height, offset = mount or (4.40, -.38)
        UsdGeom.Xformable(lamp).AddTranslateOp().Set(Gf.Vec3d(*vector((x, height, z+offset))))
    beam = UsdLux.DiskLight.Define(stage, WORLD + "/Robot/Beam")
    beam.CreateRadiusAttr(.08)
    beam.CreateIntensityAttr(style["headlightIntensity"])
    beam.CreateColorAttr(Gf.Vec3f(.83, .90, 1))
    UsdLux.ShapingAPI.Apply(beam.GetPrim()).CreateShapingConeAngleAttr(41)
    UsdGeom.Xformable(beam).AddTranslateOp().Set(Gf.Vec3d(0, -.15, .02))


def signals(stage, manifest):
    for label, color in (("Red", (1, .009, .006)), ("Green", (.009, 1, .24)), ("Off", (.025, .027, .026))):
        mat = UsdShade.Material.Define(stage, f"/Materials/{label}")
        shader(stage, mat, .31, emission=None if label == "Off" else tuple(c*7 for c in color)).CreateInput(
            "diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    for i, post in enumerate(manifest["posts"]):
        face = post.get("face", .153)
        for height, label in ((post.get("redY", 2.505), "Red"), (post.get("greenY", 2.285), "Green")):
            path = f"{WORLD}/Signals/S{i}{label}"
            anchor = UsdGeom.Xform.Define(stage, path)
            anchor.AddTranslateOp().Set(Gf.Vec3d())
            for side, (dx, dz) in enumerate(((face, 0), (-face, 0), (0, face), (0, -face))):
                for material, parent, offset in ((label, path, .010), ("Off", WORLD+f"/Signals/Off{i}{label}", 0)):
                    lens = UsdGeom.Sphere.Define(stage, f"{parent}/Lens{side}")
                    lens.CreateRadiusAttr(1)
                    lens.AddTranslateOp().Set(Gf.Vec3d(*vector((
                        post["x"]+dx*(1+offset/face), height, post["z"]+dz*(1+offset/face)))))
                    lens.AddScaleOp().Set(Gf.Vec3f(.022 if dx else .071, .022 if dz else .071, .068))
                    UsdShade.MaterialBindingAPI.Apply(lens.GetPrim()).Bind(
                        UsdShade.Material.Get(stage, f"/Materials/{material}"))


def render_products(stage, style):
    setup = UsdRender.Settings.Define(stage, "/Render/Settings")
    setup.CreateCameraRel().SetTargets([CAMERA])
    stage.SetMetadata("renderSettingsPrimPath", "/Render/Settings")
    color = UsdRender.Var.Define(stage, COLOR_OUTPUT)
    color.CreateSourceNameAttr("LdrColor")
    if style.get("atmosphere"):
        UsdRender.Var.Define(stage, LIVE_DEPTH).CreateSourceNameAttr("DistanceToCameraSD")
        UsdRender.Var.Define(stage, PATH_DEPTH).CreateSourceNameAttr("PtZDepth")
    for method, path in RENDER_PRODUCTS.items():
        product = UsdRender.Product.Define(stage, path)
        product.CreateResolutionAttr(Gf.Vec2i(style["width"], style["height"]))
        product.CreateCameraRel().SetTargets([CAMERA])
        outputs = [COLOR_OUTPUT]
        if style.get("atmosphere"):
            outputs.append(PATH_DEPTH if method == "city-path" else LIVE_DEPTH)
        product.CreateOrderedVarsRel().SetTargets(outputs)
        prim = product.GetPrim()
        mode = "RealTimePathTracing" if method == "city-rtx" else "PathTracing"
        prim.CreateAttribute("omni:rtx:rendermode", Sdf.ValueTypeNames.Token).Set(mode)
        if method == "city-path":
            prim.CreateAttribute("omni:rtx:pt:samplesPerPixel", Sdf.ValueTypeNames.UInt).Set(style["pathSamples"])
            prim.CreateAttribute("omni:rtx:pt:samplesPerIteration", Sdf.ValueTypeNames.Int).Set(8)
            prim.CreateAttribute("omni:rtx:pt:limits:maxBounces", Sdf.ValueTypeNames.UInt).Set(7)
            if style.get("atmosphere"):
                prim.CreateAttribute("omni:rtx:pathtracing:zDepthMin", Sdf.ValueTypeNames.Float).Set(0)
                prim.CreateAttribute("omni:rtx:pathtracing:zDepthMax", Sdf.ValueTypeNames.Float).Set(PATH_DEPTH_RANGE)
    setup.CreateProductsRel().SetTargets(list(RENDER_PRODUCTS.values()))


def new_stage(target):
    stage = Usd.Stage.CreateNew(str(target))
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, WORLD).GetPrim())
    return stage


def camera_and_materials(stage, style, leaves):
    UsdGeom.Xform.Define(stage, WORLD + "/Robot").AddTransformOp().Set(Gf.Matrix4d(1))
    camera = UsdGeom.Camera.Define(stage, CAMERA)
    camera.CreateHorizontalApertureAttr(36)
    camera.CreateVerticalApertureAttr(36*style["height"]/style["width"])
    camera.CreateClippingRangeAttr(Gf.Vec2f(.055, 155))
    camera.CreateFocalLengthAttr(21)
    exposure = style["exposure"]
    camera.CreateExposureAttr(0)
    camera.CreateExposureFStopAttr(exposure["aperture"])
    camera.CreateExposureIsoAttr(exposure["iso"])
    camera.CreateExposureTimeAttr(exposure["seconds"])
    camera.CreateExposureResponsivityAttr(1)
    if style.get("urbanDesign"):
        urban_district.materials(stage, style)
    return materials(stage, style, leaves)


def static_meshes(stage, manifest, style, source, surface):
    meshes(stage, WORLD + "/City", rows(source / manifest["world"]), surface)
    meshes(stage, WORLD + "/Signs", rows(source / manifest["signs"]), surface)
    storefronts(stage, manifest, style)
    if manifest.get("districtDesign"):
        manifest["districtGeometry"] = urban_district.build(stage, manifest)
    if district := manifest.get("nativeDistrict"):
        asset = UsdGeom.Xform.Define(stage, WORLD + "/Authored")
        path = os.path.relpath(STREET_KIT / district, Path(stage.GetRootLayer().realPath).parent)
        asset.GetPrim().GetReferences().AddReference(path, "/Asset")
    if assets := manifest.get("streetAssets"):
        root = Path(stage.GetRootLayer().realPath).parent
        asset_files = json.loads((STREET_KIT / "manifest.json").read_text())
        for i, item in enumerate(assets):
            if item["asset"] not in asset_files:
                continue
            model = STREET_KIT / asset_files[item["asset"]]["file"]
            asset = UsdGeom.Xform.Define(stage, WORLD + f"/StreetAssets/A{i}")
            asset.GetPrim().GetReferences().AddReference(os.path.relpath(model, root), "/Asset")
            asset.GetPrim().SetInstanceable(True)
            dx, dy = item["x2"] - item["x1"], item["z2"] - item["z1"]
            if "yaw" in item:
                cx = (item["x1"] + item["x2"]) * 0.5
                cy = -(item["z1"] + item["z2"]) * 0.5
                asset.AddTranslateOp().Set(Gf.Vec3d(cx, cy, item["y"]))
                asset.AddRotateZOp().Set(float(item["yaw"]))
                asset.AddScaleOp().Set(Gf.Vec3f(float(item.get("w", dx)), float(item.get("d", dy)), float(item["height"])))
                asset.AddTranslateOp(opSuffix="center").Set(Gf.Vec3d(-0.5, -0.5, 0.0))
            else:
                asset.AddTranslateOp().Set(Gf.Vec3d(item["x1"], -item["z2"], item["y"]))
                asset.AddScaleOp().Set(Gf.Vec3f(dx, dy, item["height"]))


def library_scope(stage):
    library = UsdGeom.Scope.Define(stage, "/Library")
    library.CreateVisibilityAttr("invisible")


def finish(stage, manifest, style, prototypes):
    actor_instances(stage, manifest, prototypes)
    lights(stage, manifest, style)
    signals(stage, manifest)
    render_products(stage, style)
    stage.GetRootLayer().Save()


def build(manifest_path, style_path, target):
    manifest = json.loads(manifest_path.read_text())
    style = json.loads(style_path.read_text())
    target.unlink(missing_ok=True)
    stage = new_stage(target)
    leaves = target.parent / "foliage.png"
    Image.open(ASSETS / "leaves.webp").convert("RGBA").save(leaves)
    surface = camera_and_materials(stage, style, leaves)
    source = manifest_path.parent
    static_meshes(stage, manifest, style, source, surface)
    library_scope(stage)
    finish(stage, manifest, style, actor_prototypes(stage, manifest, source, surface))
    print(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "style", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(args.manifest.resolve(), args.style.resolve(), args.output.resolve())
