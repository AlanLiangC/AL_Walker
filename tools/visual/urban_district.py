"""Metre-scale, architecturally articulated, batched street architecture over CityNav's shared parcel world."""
from collections import defaultdict
import math
import os
from pathlib import Path
from random import Random

import numpy as np
from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt

from streetscape import Details, atlas_uv, bouquet, fire_escape, landscape, shop

ROOT = Path(__file__).resolve().parents[2] / "assets/visual"
KIT = ROOT / "urban-kit"

# (bay_width, window_inset, sill_height, skyline_setback, style_tag)
FAMILIES = {
    "boulevard":  (3.10, .36, .76, 10, "mixed"),
    "oldtown":    (2.15, .44, .92, 10, "historic"),
    "school":     (3.30, .38, .96, 18, "collegiate"),
    "transit":    (4.20, .30, .58, 12, "civic"),
    "works":      (4.60, .62, 1.48, 14, "industrial"),
    "park":       (2.85, .46, .92, 24, "residential"),
    "waterfront": (2.95, .44, .78, 22, "coastal"),
    "market":      (2.45, .32, .88, 11, "market"),
    "nightmarket": (2.25, .30, .86, 10, "market"),
    "plaza":       (3.40, .28, .62, 14, "civic"),
    "clinic":      (3.30, .34, .88, 14, "modern"),
    "office":     (2.60, .20, .42, 11, "office"),
    "campus":     (3.15, .44, .92, 20, "collegiate"),
    "depot":      (5.00, .62, 1.50, 20, "industrial"),
}

FAMILY_PALETTES = {
    "boulevard":  ("Brick", "Plaster", "Stone", "BrickRed"),
    "oldtown":    ("Plaster", "BrickRed", "Stone", "Brick"),
    "school":     ("BrickRed", "Stone", "BrickRed", "Plaster"),
    "transit":    ("Concrete", "Stone", "Plaster", "Concrete"),
    "works":      ("Brick", "Concrete", "Corrugated", "Brick"),
    "park":       ("Plaster", "BrickRed", "Stone", "Plaster"),
    "waterfront": ("Plaster", "Stone", "Plaster", "BrickRed"),
    "market":      ("Plaster", "BrickRed", "Brick", "Stone"),
    "nightmarket": ("BrickRed", "Plaster", "Brick", "Stone"),
    "plaza":       ("Stone", "Concrete", "Plaster", "Stone"),
    "clinic":      ("Plaster", "Concrete", "Stone", "Plaster"),
    "office":     ("Concrete", "Stone", "Concrete", "Plaster"),
    "campus":     ("BrickRed", "Stone", "Plaster", "Brick"),
    "depot":      ("Corrugated", "Concrete", "Brick", "Corrugated"),
}


def _hash(a, b=0, c=0):
    v = (int(a) * 374761393 + int(b) * 668265263 + int(c) * 2147483647) & 0xFFFFFFFF
    v = ((v ^ (v >> 13)) * 1274126177) & 0xFFFFFFFF
    return (v ^ (v >> 16)) & 0xFFFFFFFF


def _tex_exists(name):
    return (KIT / "textures" / f"{name}_diff.jpg").is_file()


def materials(stage, style):
    result = {}
    brick_red = "brick_wall_02" if _tex_exists("brick_wall_02") else "brick_wall_10"
    plaster_tex = "painted_plaster_wall" if _tex_exists("painted_plaster_wall") else "concrete_wall_008"
    stone_tex = "sandstone_blocks_05" if _tex_exists("sandstone_blocks_05") else "concrete_wall_008"
    corrugated_tex = "corrugated_iron_02" if _tex_exists("corrugated_iron_02") else "concrete_wall_008"
    slate_tex = "roof_slates_02" if _tex_exists("roof_slates_02") else None
    is_night = bool(style.get("headlightIntensity"))

    definitions = {
        "Brick":          ((.48, .28, .20), .82, 0.0, "brick_wall_10"),
        "BrickRed":       ((.54, .28, .20), .80, 0.0, brick_red),
        "Concrete":       ((.54, .54, .52), .84, 0.0, "concrete_wall_008"),
        "Plaster":        ((.72, .68, .61), .82, 0.0, plaster_tex),
        "Stone":          ((.58, .55, .49), .78, 0.0, stone_tex),
        "Corrugated":     ((.42, .44, .46), .56, .45, corrugated_tex),
        "RoofSlate":      ((.16, .18, .21), .66, .08, slate_tex),
        "Trim":           ((.64, .61, .56), .74, 0.0, "concrete_wall_008"),
        "Metal":          ((.055, .062, .068), .34, .82, None),
        "Brass":          ((.48, .36, .19), .28, .86, None),
        "Glass":          ((.032, .048, .062), .06, .12, None),
        "GlassOffice":    ((.042, .072, .098), .05, .20, None),
        "GlassLit":       ((.065, .052, .034), .08, .05, None),
        "Roof":           ((.12, .125, .13), .84, .10, None),
        "Interior":       ((.65, .65, .65), .10, 0.0, "backwalls"),
        "InteriorWall":   ((.085, .075, .068), .76, 0.0, None),
        "Planting":       ((.10, .16, .06), .88, 0.0, None),
        "Lantern":        ((.91, .15, .02), .42, 0.0, None),
        "ShopCove":       ((.98, .86, .66), .20, 0.0, None),
        "Signs":          ((.45, .45, .45), .55, .05, "marquees"),
        "Terracotta":     ((.46, .21, .13), .80, 0.0, None),
        "Curtain":        ((.72, .68, .60), .88, 0.0, None),
    }
    for name, (color, roughness, metallic, image) in definitions.items():
        mat = UsdShade.Material.Define(stage, "/UrbanMaterials/" + name)
        sh = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("Surface"))
        sh.CreateIdAttr("UsdPreviewSurface")
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
        sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1.0)
        mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
        if name == "Planting":
            color = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("Color"))
            color.CreateIdAttr("UsdPrimvarReader_float3")
            color.CreateInput("varname", Sdf.ValueTypeNames.String).Set("displayColor")
            sh.GetInput("diffuseColor").ConnectToSource(color.CreateOutput("result", Sdf.ValueTypeNames.Float3))
            if style.get("snowCoat"):
                sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.26,.32,.38))
        elif name == "Lantern":
            sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(6.3, .65, .07) if is_night else Gf.Vec3f(2.1, .18, .02))
        elif name == "GlassLit":
            sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(3.2, 2.0, .85) if is_night else Gf.Vec3f(0.08, 0.06, 0.03))
        elif name == "ShopCove":
            sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(8.0, 5.2, 2.4) if is_night else Gf.Vec3f(2.4, 1.9, 1.2))
        if image:
            uv = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("UV"))
            uv.CreateIdAttr("UsdPrimvarReader_float2")
            uv.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
            uv.CreateOutput("result", Sdf.ValueTypeNames.Float2)
            channels = (("Color", "diff", "diffuseColor"),) if name in ("Interior", "Signs") else (
                ("Color", "diff", "diffuseColor"),
                ("Normal", "nor_gl", "normal"),
                ("Roughness", "rough", "roughness"),
            )
            for channel, suffix, input_name in channels:
                tex = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild(channel))
                tex.CreateIdAttr("UsdUVTexture")
                path = KIT / (image + ".png") if name in ("Interior", "Signs") else KIT / "textures" / f"{image}_{suffix}.jpg"
                tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(
                    os.path.relpath(path, Path(stage.GetRootLayer().realPath).parent)))
                tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB" if channel == "Color" else "raw")
                tex.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
                tex.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
                tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(uv.ConnectableAPI(), "result")
                if channel == "Normal":
                    tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(2, 2, 2, 1))
                    tex.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(-1, -1, -1, 0))
                output = "r" if channel == "Roughness" else "rgb"
                sh.CreateInput(input_name, Sdf.ValueTypeNames.Float if output == "r" else Sdf.ValueTypeNames.Normal3f
                               if channel == "Normal" else Sdf.ValueTypeNames.Color3f).ConnectToSource(
                    tex.CreateOutput(output, Sdf.ValueTypeNames.Float if output == "r" else Sdf.ValueTypeNames.Float3))
        result[name] = mat
    return result


class Batch:
    def __init__(self):
        self.details = Details()
        self.data = defaultdict(lambda: [[], [], []])

    def quad(self, block, material, corners, uv=None):
        # Avoid a NumPy allocation and three general-purpose array conversions
        # per quad. The batched output is converted once, at the USD boundary.
        (x, y, z), (a, b, c), (d, e, f), _ = corners
        a, b, c, d, e, f = a-x, b-y, c-z, d-x, e-y, f-z
        nx, ny, nz = b*f-c*e, c*d-a*f, a*e-b*d
        length = math.sqrt(nx*nx + ny*ny + nz*nz)
        if length < 1e-9:
            return
        points, normals, texcoords = self.data[(block, material)]
        points.extend(corners)
        normals.extend([(nx/length, ny/length, nz/length)] * 4)
        texcoords.extend(uv if uv is not None else ((0, 0), (1, 0), (1, 1), (0, 1)))

    def box(self, block, material, low, high, uv_scale=2.2):
        x, y, z = low
        X, Y, Z = high
        dx, dy, dz = max(1e-4, X - x), max(1e-4, Y - y), max(1e-4, Z - z)
        s = uv_scale
        self.quad(block, material, ((x, y, z), (X, y, z), (X, y, Z), (x, y, Z)),
                  ((0, 0), (dx / s, 0), (dx / s, dz / s), (0, dz / s)))
        self.quad(block, material, ((X, Y, z), (x, Y, z), (x, Y, Z), (X, Y, Z)),
                  ((0, 0), (dx / s, 0), (dx / s, dz / s), (0, dz / s)))
        self.quad(block, material, ((x, Y, z), (x, y, z), (x, y, Z), (x, Y, Z)),
                  ((0, 0), (dy / s, 0), (dy / s, dz / s), (0, dz / s)))
        self.quad(block, material, ((X, y, z), (X, Y, z), (X, Y, Z), (X, y, Z)),
                  ((0, 0), (dy / s, 0), (dy / s, dz / s), (0, dz / s)))
        self.quad(block, material, ((x, y, Z), (X, y, Z), (X, Y, Z), (x, Y, Z)),
                  ((0, 0), (dx / s, 0), (dx / s, dy / s), (0, dy / s)))

    def mansard_roof(self, block, material, x1, y1, x2, y2, z_base, z_top, inset):
        """Sloped mansard / hipped roof cap strictly within [x1,x2]x[y1,y2]."""
        ix = min(inset, (x2 - x1) * 0.38)
        iy = min(inset, (y2 - y1) * 0.38)
        tx1, ty1, tx2, ty2 = x1 + ix, y1 + iy, x2 - ix, y2 - iy
        s = 2.4
        dx, dy, dz = (x2 - x1) / s, (y2 - y1) / s, math.hypot(inset, z_top - z_base) / s
        self.quad(block, material, ((x1, y1, z_base), (x2, y1, z_base), (tx2, ty1, z_top), (tx1, ty1, z_top)),
                  ((0, 0), (dx, 0), (dx, dz), (0, dz)))
        self.quad(block, material, ((x2, y2, z_base), (x1, y2, z_base), (tx1, ty2, z_top), (tx2, ty2, z_top)),
                  ((0, 0), (dx, 0), (dx, dz), (0, dz)))
        self.quad(block, material, ((x1, y2, z_base), (x1, y1, z_base), (tx1, ty1, z_top), (tx1, ty2, z_top)),
                  ((0, 0), (dy, 0), (dy, dz), (0, dz)))
        self.quad(block, material, ((x2, y1, z_base), (x2, y2, z_base), (tx2, ty2, z_top), (tx2, ty1, z_top)),
                  ((0, 0), (dy, 0), (dy, dz), (0, dz)))
        self.quad(block, "Roof", ((tx1, ty1, z_top), (tx2, ty1, z_top), (tx2, ty2, z_top), (tx1, ty2, z_top)))

    def save(self, stage, mats):
        triangles = 0
        for (block, name), (points, normals, uv) in self.data.items():
            mesh = UsdGeom.Mesh.Define(stage, f"/World/District/B{block}/{name}")
            mesh.CreateSubdivisionSchemeAttr("none")
            mesh.CreateDoubleSidedAttr(False)
            mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.asarray(points, np.float32)))
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.asarray(normals, np.float32)))
            mesh.SetNormalsInterpolation("vertex")
            mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(points) // 4, 4, np.int32)))
            mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.arange(len(points), dtype=np.int32)))
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(
                Vt.Vec2fArray.FromNumpy(np.asarray(uv, np.float32)))
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mats[name])
            triangles += len(points) // 2
        return {"batches": len(self.data), "triangles": triangles}


def subdivide_parcel(item, index, family, backdrop=False):
    """Subdivide wide parcels into distinct adjacent townhouses/buildings strictly inside the original parcel."""
    if backdrop or family in ("works", "depot", "clinic", "transit"):
        return [item]
    w = item["x2"] - item["x1"]
    d = item["z2"] - item["z1"]
    split_x = w >= d
    span = w if split_x else d
    min_sub = 7.2 if family == "oldtown" else 8.8
    if span < min_sub * 1.85:
        return [item]
    count = 3 if span >= min_sub * 2.85 else 2
    subs = []
    # Small deterministic uneven split ratios for organic rhythm
    weights = [0.85 + ((_hash(index, k, 11) % 30) / 100.0) for k in range(count)]
    total = sum(weights)
    cursor = item["x1"] if split_x else item["z1"]
    base_floors = item.get("floors", max(2, min(7, round(item["height"] / 3.2))))
    for k in range(count):
        seg = span * weights[k] / total
        nxt = (item["x2"] if split_x else item["z2"]) if k == count - 1 else cursor + seg
        h_var = ((_hash(index, k, 29) % 3) - 1)  # -1, 0, +1 floor variation
        floors = max(2, min(8 if family == "office" else 6, base_floors + h_var))
        ground_h = 3.55 + ((_hash(index, k, 41) % 5) * 0.10)
        floor_h = 3.05 + ((_hash(index, k, 53) % 4) * 0.08)
        sub = dict(item)
        if split_x:
            sub["x1"], sub["x2"] = cursor, nxt
        else:
            sub["z1"], sub["z2"] = cursor, nxt
        sub["floors"] = floors
        sub["height"] = ground_h + (floors - 1) * floor_h
        sub["subIndex"] = k
        subs.append(sub)
        cursor = nxt
    return subs


def building(batch, item, index, family, backdrop=False):
    x1, x2, y1, y2 = item["x1"], item["x2"], -item["z2"], -item["z1"]
    width, depth = x2 - x1, y2 - y1
    if width < 1.5 or depth < 1.5:
        return
    sub_idx = item.get("subIndex", 0)
    seed_id = index * 17 + sub_idx * 5 + (item.get("block", 0) * 37 if backdrop else 0)
    h0 = _hash(seed_id, 1)
    h1 = _hash(seed_id, 2)
    h2 = _hash(seed_id, 3)

    bay_width, window_inset, sill, _, style_tag = FAMILIES.get(family, FAMILIES["boulevard"])
    palette = FAMILY_PALETTES.get(family, FAMILY_PALETTES["boulevard"])
    wall = palette[h0 % len(palette)]
    # Ground floor plinth material often contrasts with upper floors (classic stone/brick base)
    ground_wall = "Stone" if style_tag in ("mixed", "historic", "collegiate", "coastal", "modern", "civic") else (
        "Concrete" if style_tag == "office" else ("Brick" if wall == "Corrugated" else wall))
    trim_mat = "Metal" if style_tag in ("office", "industrial") else "Trim"
    glass_mat = "GlassOffice" if style_tag in ("office", "civic", "modern") else "Glass"

    floors = item.get("floors", max(1, min(8, round(item["height"] / 3.2))))
    height = float(item["height"])
    ground_floor = min(height, 3.65 if item.get("storefront", False) else 3.45)
    floor_height = (height - ground_floor) / max(1, floors - 1)
    block = item.get("block", index)
    if backdrop:
        # Shared groups by street edge. No modelled backs or window returns
        # outside the walkable bounds.
        block = 500 + (block - 200) // 25
    else:
        block = int(block) // 2

    use_mansard = (not backdrop or h2 % 3 == 0) and (
        (style_tag in ("historic", "collegiate", "residential", "coastal") and floors <= 5)
        or (style_tag in ("mixed", "market") and h2 % 3 == 0 and floors <= 5)
    )
    is_office = style_tag == "office"
    is_industrial = style_tag == "industrial"
    has_balconies = (not backdrop) and style_tag in ("mixed", "historic", "market", "coastal", "residential") and (h1 % 2 == 0)
    has_louvers = (not backdrop) and style_tag in ("modern", "civic", "office") and (h2 % 2 == 0)

    sides = (
        ((x1, y1), (1, 0), (0, -1), width),
        ((x2, y1), (0, 1), (1, 0), depth),
        ((x2, y2), (-1, 0), (0, 1), width),
        ((x1, y2), (0, -1), (-1, 0), depth),
    )

    for side, (origin, tangent, normal, span) in enumerate(sides):
        def point(u, h, recess=0.0):
            return (
                origin[0] + tangent[0] * u - normal[0] * recess,
                origin[1] + tangent[1] * u - normal[1] * recess,
                h,
            )

        def panel(mat, u, U, h, H, recess=0.0, uv=None, scale=2.2, custom=None):
            if U - u < 1e-4 or H - h < 1e-4:
                return
            if mat.startswith("Glass") and uv is None:
                # One stable ID per pane, with local [0,1] coordinates for blinds.
                k = _hash(seed_id, side*201 + int(u*5), int(h*10)) % 32
                uv = ((k+.02,.02), (k+.98,.02), (k+.98,.98), (k+.02,.98))
            batch.quad(
                block, mat,
                custom or (point(u, h, recess), point(U, h, recess), point(U, H, recess), point(u, H, recess)),
                uv if uv is not None else ((u / scale, h / scale), (U / scale, h / scale),
                                           (U / scale, H / scale), (u / scale, H / scale)),
            )

        def box_face(mat, u, U, h, H, r_front, r_back):
            """Draw a shallow projecting/recessed architectural molding box on this wall face."""
            panel(mat, u, U, h, H, r_front)
            # Top & bottom faces
            batch.quad(block, mat, (point(u, H, r_front), point(U, H, r_front), point(U, H, r_back), point(u, H, r_back)))
            batch.quad(block, mat, (point(u, h, r_back), point(U, h, r_back), point(U, h, r_front), point(u, h, r_front)))
            # Left & right returns
            batch.quad(block, mat, (point(u, h, r_back), point(u, h, r_front), point(u, H, r_front), point(u, H, r_back)))
            batch.quad(block, mat, (point(U, h, r_front), point(U, h, r_back), point(U, H, r_back), point(U, H, r_front)))

        def window_frame(u, U, h, H, depth_recess=0.18, frame_mat="Metal", w_mat=wall, add_lintel=True):
            # Outer perimeter frame recessed slightly into reveal
            ft = 0.048
            panel(frame_mat, u, u + ft, h, H, depth_recess - 0.04)
            panel(frame_mat, U - ft, U, h, H, depth_recess - 0.04)
            panel(frame_mat, u, U, h, h + ft, depth_recess - 0.04)
            panel(frame_mat, u, U, H - ft, H, depth_recess - 0.04)
            # Window masonry reveals (left, right, top soffit, bottom sill)
            batch.quad(block, w_mat, (point(u, h, 0), point(u, h, depth_recess), point(u, H, depth_recess), point(u, H, 0)))
            batch.quad(block, w_mat, (point(U, h, depth_recess), point(U, h, 0), point(U, H, 0), point(U, H, depth_recess)))
            batch.quad(block, w_mat, (point(u, H, depth_recess), point(U, H, depth_recess), point(U, H, 0), point(u, H, 0)))
            # Projecting stone sill
            box_face("Trim", u - 0.08, U + 0.08, h - 0.09, h + 0.01, -0.075, depth_recess)
            # Projecting lintel header on classic/historic/mixed/collegiate facades
            if add_lintel and not is_office:
                box_face("Trim", u - 0.07, U + 0.07, H, H + 0.13, -0.055, 0.0)

        bays = max(1, round(span / bay_width))
        step = span / bays

        if backdrop:
            # Street-facing silhouettes only. The first row keeps window heads,
            # balconies and shop windows. The outer ring drops all narrow trim.
            if origin[0]*normal[0] + origin[1]*normal[1] < 0 or abs(normal[0]*origin[0] + normal[1]*origin[1]) < 56:
                panel(wall, 0, span, 0, height + .13)
                panel(trim_mat, 0, span, height - .11, height + .14, -.09)
                for floor in range(floors):
                    z = ground_floor + (floor - 1)*floor_height if floor else 0
                    bot = z + (.56 + (h2 % 5)*.097 if floor else .39)
                    top = z + (floor_height if floor else ground_floor) - .44 - (h0 % 3)*.08
                    for bay in range(bays):
                        border = (.15, .29, .41)[h1 % 3]
                        a, b = step * bay + border, step * (bay + 1) - border
                        if index < 400 and floor == 0 and bay == bays//2:
                            panel("Metal",a-.08,b+.08,.02,top+.11,-.04)
                            panel(glass_mat,a+.08,b-.08,.13,top-.19,-.07)
                            box_face(trim_mat,a-.22,b+.22,top-.03,top+.14,-.96,0)
                        else:
                            panel(glass_mat, a, b, bot, top, -.04)
                        if index < 400:
                            mid = .5*(a+b)
                            panel("Metal", mid-.037, mid+.037, bot, top, -.081)
                            if h2 % 3 == 0:
                                panel("Metal",a,b,top-.46,top-.395,-.082)
                            panel(trim_mat, a-.07, b+.07, bot-.12, bot, -.10)
                    if index < 400 and floor and h0 % 2:
                        panel(trim_mat, 0, span, z-.10, z+.07, -.085)
                if index < 400 and h0 % 2 == 0:
                    for bay in range(0,bays+1,2):
                        pos = min(span-.12,max(.12,step*bay))
                        box_face(trim_mat,pos-.095,pos+.095,0,height+.1,-.18,0)
            else:
                panel(wall, 0, span, 0, height+.12)
            continue

        # Subtle corner pilasters / vertical fins framing the building edges
        if not backdrop and span > 4.2 and not is_industrial:
            pil_w = 0.28 if is_office else 0.34
            box_face(ground_wall if style_tag == "collegiate" else trim_mat, 0.0, pil_w, 0.0, height, -0.04, 0.0)
            box_face(ground_wall if style_tag == "collegiate" else trim_mat, span - pil_w, span, 0.0, height, -0.04, 0.0)

        # Vertical rainwater downspout near one corner on realistic facades
        if not backdrop and (side + h0) % 2 == 0 and span > 5.0:
            dx = 0.24
            box_face("Metal", dx - 0.035, dx + 0.035, 0.08, height - 0.12, -0.08, -0.01)

        if (not has_balconies and floors>2 and span>6.5 and side==h0%4 and
                style_tag in ("historic","industrial","mixed","market")):
            fire_escape(batch.details,point,box_face,span*.5,ground_floor,floor_height,min(floors-1,4))

        for floor in range(floors):
            lo = 0.0 if floor == 0 else ground_floor + (floor - 1) * floor_height
            hi = ground_floor if floor == 0 else lo + floor_height
            cur_wall = ground_wall if floor == 0 else wall

            for bay in range(bays):
                a, b = bay * step, (bay + 1) * step
                is_shop = floor == 0 and not backdrop and bool(item.get("storefront", True))
                is_loading = is_industrial and floor == 0 and side in (0, 2) and step > 2.6 and (bay % 2 == 0)
                is_lobby = (is_office or style_tag in ("civic", "modern", "collegiate")) and floor == 0 and not backdrop and not is_shop and (bay == bays // 2)
                is_door_bay = is_shop and (bay == bays // 2) and (bays >= 2)

                if is_shop:
                    setback = min(.72, step*.32)
                    u = a + (setback if bay == 0 else .18)
                    U = b - (setback if bay == bays-1 else .18)
                    h = lo + (0.04 if is_door_bay else 0.54)
                    H = hi - 0.72
                elif is_lobby:
                    u, U = a + 0.24, b - 0.24
                    h, H = lo + 0.04, hi - 0.48
                elif is_loading:
                    u, U = a + 0.32, b - 0.32
                    h, H = lo + 0.04, hi - 0.55
                elif is_office:
                    u, U = a + 0.14, b - 0.14
                    h, H = lo + 0.36, hi - 0.38
                else:
                    u, U = a + window_inset, b - window_inset
                    h = lo + (0.28 if (has_balconies and floor >= 1 and (bay + floor) % 2 == 0) else sill)
                    H = hi - 0.50

                if U - u < 0.45 or H - h < 0.45:
                    panel(cur_wall, a, b, lo, hi)
                    continue

                # Surrounding masonry wall sections
                panel("Stone" if floor == 0 else cur_wall, a, b, lo, h)
                panel(cur_wall, a, b, H, hi)
                panel(cur_wall, a, u, h, H)
                panel(cur_wall, U, b, h, H)

                if is_shop:
                    key = _hash(seed_id, side, bay)
                    # Limit paired corner displays to a single bay of depth at
                    # corners. The back wall never crosses the parcel midline.
                    deep = min(1.34, .39*(depth if side%2 == 0 else width), u-.012, span-U-.012)
                    tile = _hash(seed_id, bay//2, 7+side) % 16
                    if family == "waterfront":
                        tile = (0,4,8,3,12,6)[tile%6]
                    if family == "nightmarket":
                        tile = (3,7,10,11,14,15)[tile%6]
                    box_face("Stone",a,b,0,.18,-.045,0)
                    batch.quad(block,"InteriorWall",(point(u,h),point(u,h,deep),point(u,H,deep),point(u,H)))
                    batch.quad(block,"InteriorWall",(point(U,h,deep),point(U,h),point(U,H),point(U,H,deep)))
                    batch.quad(block,"InteriorWall",(point(u,H,deep),point(U,H,deep),point(U,H),point(u,H)))
                    batch.quad(block,"Stone",(point(u,h),point(U,h),point(U,h,deep),point(u,h,deep)))
                    box_face("Metal",a,b,3.06,3.59,-.063,0)
                    shop(batch.details,key,family,tile,point,panel,box_face,u,U,h,H,deep,is_door_bay,
                         fascia=bay%2 == 0)
                elif is_lobby:
                    window_frame(u, U, h, H, depth_recess=0.26, frame_mat="Metal", w_mat=cur_wall, add_lintel=False)
                    panel("GlassOffice", u, U, h, H, 0.24)
                    mid = (u + U) * 0.5
                    panel("Metal", mid - 0.035, mid + 0.035, h, H, 0.22)
                    # Sleek cantilevered glass/steel entrance canopy + flanking sconces
                    box_face("Metal", a - 0.10, b + 0.10, H + 0.08, H + 0.22, -0.95, 0.0)
                    tile = {"transit":16,"clinic":18,"campus":19,"school":23}.get(family,17)
                    panel("Signs", a, b, H+.08, H+.59, -.97, atlas_uv(tile,6))
                    panel("ShopCove", u + 0.15, U - 0.15, H + 0.04, H + 0.075, -0.55)
                    for su in (a + 0.12, b - 0.12):
                        box_face("Metal", su - 0.045, su + 0.045, 2.20, 2.46, -0.09, 0.0)
                        box_face("ShopCove", su - 0.035, su + 0.035, 2.24, 2.42, -0.13, -0.08)

                elif is_loading:
                    window_frame(u, U, h, H, depth_recess=0.22, frame_mat="Metal", w_mat=cur_wall, add_lintel=False)
                    panel("Corrugated", u, U, h, H, 0.20)
                    panel("Signs",u,U,H+.04,H+.51,-.70,atlas_uv(22 if family=="depot" else 21,6))
                    for seam in np.arange(h + 0.24, H - 0.10, 0.28):
                        panel("Metal", u, U, seam, seam + 0.022, 0.18)
                    # Industrial steel rain hood over loading bay
                    box_face("Metal", a + 0.06, b - 0.06, H + 0.06, H + 0.20, -0.68, 0.0)

                else:
                    recess = 0.12 if is_office else 0.18
                    window_frame(u, U, h, H, depth_recess=recess, frame_mat="Metal", w_mat=cur_wall)
                    win_hash = _hash(seed_id, floor * 13 + bay, side)
                    use_lit = (not backdrop) and (win_hash % 5 == 0)
                    panel("GlassLit" if use_lit else glass_mat, u, U, h, H, recess - 0.02)
                    # Subtle lived-in roller blind / curtain valance on select non-office windows
                    if not backdrop and not is_office and not is_industrial and (win_hash % 3 == 1):
                        drop = (H - h) * (0.22 + (win_hash % 3) * 0.12)
                        panel("Curtain", u + 0.05, U - 0.05, H - drop, H - 0.05, recess - 0.032)
                    # Mullions & sash bars
                    mid = (u + U) * 0.5
                    panel("Metal", mid - 0.024, mid + 0.024, h, H, recess - 0.045)
                    if not is_office and (H - h) > 1.15:
                        transom = h + (H - h) * 0.68
                        panel("Metal", u, U, transom - 0.02, transom + 0.02, recess - 0.045)
                    if is_industrial:
                        for bar_h in (h + (H - h) * 0.33, h + (H - h) * 0.66):
                            panel("Metal", u, U, bar_h - 0.018, bar_h + 0.018, recess - 0.045)

                    # Wrought-iron Juliet balcony railings + terracotta flower planter boxes on upper French windows
                    if has_balconies and floor >= 1 and (bay + floor) % 2 == 0 and (H - h) > 1.35:
                        bal_r = -0.26
                        # Thin stone balcony floor slab
                        box_face("Trim", u - 0.12, U + 0.12, h - 0.09, h + 0.01, bal_r - 0.02, 0.0)
                        # Top & bottom horizontal iron bars
                        box_face("Metal", u - 0.08, U + 0.08, h + 0.88, h + 0.92, bal_r, bal_r + 0.035)
                        box_face("Metal", u - 0.08, U + 0.08, h + 0.06, h + 0.09, bal_r, bal_r + 0.035)
                        # Vertical wrought-iron pickets
                        for px in np.arange(u - 0.05, U + 0.06, 0.18):
                            panel("Metal", px - 0.012, px + 0.012, h + 0.06, h + 0.90, bal_r)
                        # Side return rails
                        batch.quad(block, "Metal", (point(u - 0.08, h + 0.88, 0), point(u - 0.08, h + 0.88, bal_r),
                                                    point(u - 0.08, h + 0.92, bal_r), point(u - 0.08, h + 0.92, 0)))
                        batch.quad(block, "Metal", (point(U + 0.08, h + 0.88, bal_r), point(U + 0.08, h + 0.88, 0),
                                                    point(U + 0.08, h + 0.92, 0), point(U + 0.08, h + 0.92, bal_r)))
                        # Terracotta balcony planter box + greenery
                        if win_hash % 2 == 0 and (U - u) > 0.8:
                            pu1, pu2 = u + 0.12, U - 0.12
                            box_face("Terracotta", pu1, pu2, h + 0.02, h + 0.24, bal_r + 0.04, bal_r + 0.22)
                            rng = Random(win_hash)
                            for at in (.22,.49,.78):
                                bouquet(batch.details,rng,*point(pu1+(pu2-pu1)*at,h+.22,bal_r+.13),
                                        .24,.26,10,True)

                    # Modern architectural brise-soleil sun-shading louvers
                    elif has_louvers and floor >= 1:
                        for lh in (H - 0.12, H - 0.28):
                            box_face("Metal", u + 0.02, U - 0.02, lh, lh + 0.035, -0.14, 0.02)

            # Floor stringcourse / belt molding (bolder above ground floor!)
            if floor == 0:
                box_face(trim_mat, -0.03, span + 0.03, hi - 0.10, hi + 0.06, -0.095, 0.0)
            elif not is_office:
                box_face(trim_mat, -0.01, span + 0.01, hi - 0.05, hi + 0.03, -0.045, 0.0)

        # Ground-level continuous stone base plinth
        box_face("Stone", -0.02, span + 0.02, 0.0, 0.22, -0.04, 0.0)
        # Crowning roof cornice molding
        cornice_proj = -0.16 if style_tag in ("mixed", "historic", "collegiate") else -0.08
        box_face(trim_mat, -0.04, span + 0.04, height - 0.12, height + 0.16, cornice_proj, 0.0)

    if backdrop:
        if use_mansard:
            batch.mansard_roof(block, "RoofSlate", x1, y1, x2, y2, height+.11, height+1.35, 1.8)
        else:
            batch.box(block, "Roof", (x1, y1, height), (x2, y2, height+.14))
            if h2 % 2 == 0:
                batch.box(block, wall, (x1+1.2,y1+1.4,height), (x1+4.5,y1+4.8,height+1.8))
        return

    # Rooftop architecture: pitched mansard slate roof OR detailed flat parapet + mechanical penthouse
    if use_mansard:
        roof_h = min(2.4, max(1.2, min(width, depth) * 0.22))
        batch.mansard_roof(block, "RoofSlate", x1 + 0.02, y1 + 0.02, x2 - 0.02, y2 - 0.02,
                           height + 0.12, height + 0.12 + roof_h, inset=min(1.8, min(width, depth) * 0.24))
        # Classic brick chimney stack rising cleanly through mansard roofline
        if not backdrop and min(width, depth) > 4.5 and (h0 % 2 == 0):
            cx = x1 + width * (0.28 if h1 % 2 == 0 else 0.70)
            cy = y1 + depth * 0.34
            batch.box(block, "Brick", (cx - 0.34, cy - 0.28, height + 0.4),
                      (cx + 0.34, cy + 0.28, height + roof_h + 0.88))
            batch.box(block, "Trim", (cx - 0.39, cy - 0.33, height + roof_h + 0.88),
                      (cx + 0.39, cy + 0.33, height + roof_h + 0.98))
    else:
        # Raised parapet wall around roof perimeter + recessed roof deck
        parapet_h = 0.58 if is_office else 0.42
        pt = 0.28
        batch.box(block, wall, (x1, y1, height), (x2, y1 + pt, height + parapet_h))
        batch.box(block, wall, (x1, y2 - pt, height), (x2, y2, height + parapet_h))
        batch.box(block, wall, (x1, y1 + pt, height), (x1 + pt, y2 - pt, height + parapet_h))
        batch.box(block, wall, (x2 - pt, y1 + pt, height), (x2, y2 - pt, height + parapet_h))
        # Coping stone on top of parapet
        batch.box(block, trim_mat, (x1 - 0.03, y1 - 0.03, height + parapet_h),
                  (x2 + 0.03, y1 + pt + 0.03, height + parapet_h + 0.09))
        batch.box(block, trim_mat, (x1 - 0.03, y2 - pt - 0.03, height + parapet_h),
                  (x2 + 0.03, y2 + 0.03, height + parapet_h + 0.09))
        batch.box(block, trim_mat, (x1 - 0.03, y1 + pt, height + parapet_h),
                  (x1 + pt + 0.03, y2 - pt, height + parapet_h + 0.09))
        batch.box(block, trim_mat, (x2 - pt - 0.03, y1 + pt, height + parapet_h),
                  (x2 + 0.03, y2 - pt, height + parapet_h + 0.09))
        batch.quad(block, "Roof", ((x1 + pt, y1 + pt, height + 0.04), (x2 - pt, y1 + pt, height + 0.04),
                                   (x2 - pt, y2 - pt, height + 0.04), (x1 + pt, y2 - pt, height + 0.04)))
        # Rooftop mechanical penthouse / HVAC units / vents (break up flat rooflines!)
        if min(width, depth) > 5.2:
            px1 = x1 + width * 0.28
            py1 = y1 + depth * 0.28
            pw = min(3.2, width * 0.32)
            pd = min(2.8, depth * 0.32)
            ph = 1.15 if not is_office else 1.85
            batch.box(block, "Concrete" if is_office else "Metal",
                      (px1, py1, height + 0.04), (px1 + pw, py1 + pd, height + 0.04 + ph))
            batch.box(block, "Metal",
                      (px1 + pw + 0.35, py1 + 0.25, height + 0.04),
                      (px1 + pw + 1.10, py1 + 0.95, height + 0.78))


def build(stage, manifest):
    mats = materials(stage, {})
    batch = Batch()
    family = manifest.get("districtFamily", "boulevard")
    setback = FAMILIES.get(family, FAMILIES["boulevard"])[3]
    for index, item in enumerate(manifest["districtBuildings"]):
        for sub in subdivide_parcel(item, index, family, backdrop=False):
            building(batch, sub, index, family, backdrop=False)

    bounds = manifest.get("districtBounds")
    if bounds:
        # Two staggered skyline rings eliminate empty horizon cutoffs down every avenue
        # while staying batched into compact block meshes for high FPS.
        rings = ((setback, 0, 14.5, 1.0), (setback + 17.5, 7.0, 18.0, 1.45))
        for ring_idx, (offset, phase, pitch, h_scale) in enumerate(rings):
            for side in (-1, 1):
                for along_x in (True, False):
                    first, last = (bounds["x1"], bounds["x2"]) if along_x else (bounds["z1"], bounds["z2"])
                    limit = (bounds["z1"] if side < 0 else bounds["z2"]) if along_x else (bounds["x1"] if side < 0 else bounds["x2"])
                    for i, along in enumerate(np.arange(first - 18 + phase, last + 18, pitch)):
                        hh = _hash(ring_idx * 97 + i, 1 if side > 0 else 2, 1 if along_x else 2)
                        x, z = (along, limit + side * offset) if along_x else (limit + side * offset, along)
                        if family == "waterfront" and ((along_x and side == 1) or z >= bounds["z2"] - 5):
                            continue
                        if family in ("park", "waterfront", "oldtown"):
                            floors = 2 + hh % 3 if ring_idx == 0 else 4 + (hh % (10 if family == "waterfront" else 4))
                        elif family == "office":
                            floors = int(round((4 + (hh % 5)) * h_scale))
                        else:
                            floors = int(round((3 + (hh % 4)) * h_scale))
                        half_w = pitch * 0.47
                        half_d = 5.4 + (hh % 3) * 0.8
                        if not along_x:
                            half_w, half_d = half_d, half_w
                        item = {
                            "x1": float(x - half_w), "x2": float(x + half_w),
                            "z1": float(z - half_d), "z2": float(z + half_d),
                            "height": 3.5 + (floors - 1) * 3.15,
                            "floors": floors,
                            "storefront": False,
                            "block": 200 + ring_idx * 100 + (0 if side < 0 else 50) + (0 if along_x else 25) + (i % 6),
                        }
                        building(batch, item, 300 + ring_idx * 100 + i, family, backdrop=True)
    result = batch.save(stage, mats)
    if "streetscape" in manifest:
        result["street"] = landscape(stage, manifest, batch.details)
        del manifest["streetscape"]
    return result
