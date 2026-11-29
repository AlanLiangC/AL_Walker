"""Metre-scale, batched street architecture over CityNav's shared parcel world."""
from collections import defaultdict
import math
import os
from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt

ROOT = Path(__file__).resolve().parents[2] / "assets/visual"
KIT = ROOT / "urban-kit"

# Bay width, window inset, sill height, and sky-line setback in metres.
# Every profile works over the same parcels used by the navigation benchmark.
FAMILIES = {
    "boulevard": (3.2, .38, .70, 9), "oldtown": (2.05, .48, 1.02, 10),
    "school": (3.7, .39, 1.03, 21), "transit": (4.9, .36, .57, 12),
    "works": (4.8, .69, 1.54, 15), "park": (2.8, .49, .97, 27),
    "waterfront": (3.0, .58, .82, 24), "market": (2.4, .33, .96, 12),
    "clinic": (3.35, .42, 1.03, 15), "office": (2.35, .24, .43, 11),
    "campus": (3.15, .53, .93, 23), "depot": (5.2, .65, 1.52, 24),
}


def materials(stage, style):
    result = {}
    definitions = {
        "Brick": ((.44, .25, .16), .82, 0, "brick_wall_10"),
        "Plaster": ((.56, .55, .51), .84, 0, "concrete_wall_008"),
        "Stone": ((.30, .31, .30), .78, 0, None),
        "Trim": ((.40, .39, .35), .72, 0, None),
        "Metal": ((.032, .037, .039), .39, .75, None),
        "Glass": ((.025, .042, .052), .10, .08, None),
        "GlassLit": ((.055, .043, .027), .16, 0, None),
        "Roof": ((.085, .091, .094), .78, .3, None),
        "AwningRed": ((.20, .047, .029), .88, 0, None),
        "AwningGreen": ((.040, .105, .080), .88, 0, None),
        "Interior": ((.6, .6, .6), .15, 0, "shop-interiors"),
        "Signs": ((.4, .4, .4), .8, 0, "shop-signs"),
    }
    for name, (color, roughness, metallic, image) in definitions.items():
        mat = UsdShade.Material.Define(stage, "/UrbanMaterials/" + name)
        sh = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("Surface"))
        sh.CreateIdAttr("UsdPreviewSurface")
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
        sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(1)
        mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
        if name == "GlassLit":
            sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(3.0, 1.65, .65) if style.get("headlightIntensity") else Gf.Vec3f(0))
        if image:
            uv = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild("UV"))
            uv.CreateIdAttr("UsdPrimvarReader_float2")
            uv.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
            uv.CreateOutput("result", Sdf.ValueTypeNames.Float2)
            channels = (("Color", "diff", "diffuseColor"),) if name in ("Interior","Signs") else (
                ("Color", "diff", "diffuseColor"), ("Normal", "nor_gl", "normal"), ("Roughness", "rough", "roughness"))
            for channel, suffix, input_name in channels:
                tex = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild(channel))
                tex.CreateIdAttr("UsdUVTexture")
                path = KIT / (image+'.png') if name in ("Interior","Signs") else KIT / "textures" / f"{image}_{suffix}.jpg"
                tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(
                    os.path.relpath(path, Path(stage.GetRootLayer().realPath).parent)))
                tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB" if channel == "Color" else "raw")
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
        self.data = defaultdict(lambda: [[], [], []])

    def quad(self, block, material, corners, uv=None):
        a = np.asarray(corners, np.float32)
        n = np.cross(a[1] - a[0], a[2] - a[0])
        length = np.linalg.norm(n)
        if length < 1e-8:
            return
        points, normals, texcoords = self.data[(block, material)]
        points.extend(a.tolist())
        normals.extend([list(n / length)] * 4)
        texcoords.extend(uv if uv is not None else ((0, 0), (1, 0), (1, 1), (0, 1)))

    def box(self, block, material, low, high):
        x, y, z = low
        X, Y, Z = high
        self.quad(block, material, ((x,y,z),(X,y,z),(X,y,Z),(x,y,Z)))
        self.quad(block, material, ((X,Y,z),(x,Y,z),(x,Y,Z),(X,Y,Z)))
        self.quad(block, material, ((x,Y,z),(x,y,z),(x,y,Z),(x,Y,Z)))
        self.quad(block, material, ((X,y,z),(X,Y,z),(X,Y,Z),(X,y,Z)))
        self.quad(block, material, ((x,y,Z),(X,y,Z),(X,Y,Z),(x,Y,Z)))

    def save(self, stage, mats):
        triangles = 0
        for (block, name), (points, normals, uv) in self.data.items():
            mesh = UsdGeom.Mesh.Define(stage, f"/World/District/B{block}/{name}")
            mesh.CreateSubdivisionSchemeAttr("none")
            mesh.CreateDoubleSidedAttr(False)
            mesh.CreatePointsAttr(Vt.Vec3fArray(points))
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.asarray(normals,np.float32)))
            mesh.SetNormalsInterpolation("vertex")
            mesh.CreateFaceVertexCountsAttr(Vt.IntArray([4] * (len(points)//4)))
            mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(range(len(points))))
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(
                Vt.Vec2fArray.FromNumpy(np.asarray(uv,np.float32)))
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mats[name])
            triangles += len(points)//2
        return {"batches": len(self.data), "triangles": triangles}


def building(batch, item, index, family, backdrop=False):
    x1, x2, y1, y2 = item["x1"], item["x2"], -item["z2"], -item["z1"]
    width, depth = x2-x1, y2-y1
    floors = item.get("floors", max(1, min(7, round(item["height"]/3.2))))
    height = item["height"]
    ground_floor = min(height,3.5)
    floor_height = (height-ground_floor)/max(1,floors-1)
    bay_width, window_inset, sill, _ = FAMILIES.get(family,FAMILIES['boulevard'])
    block = item.get("block", index)
    wall = "Brick" if item.get("facade", "brick" if index%3 else "stone") in ("brick", "industrial") else "Plaster"
    awning = "AwningRed" if index%3 else "AwningGreen"
    sides = (((x1,y1),(1,0),(0,-1),width), ((x2,y1),(0,1),(1,0),depth),
             ((x2,y2),(-1,0),(0,1),width), ((x1,y2),(0,-1),(-1,0),depth))
    for side, (origin, tangent, normal, span) in enumerate(sides):
        def point(u, h, recess=0):
            return (origin[0]+tangent[0]*u-normal[0]*recess,
                    origin[1]+tangent[1]*u-normal[1]*recess, h)

        def panel(mat, u, U, h, H, recess=0, uv=None):
            batch.quad(block, mat, (point(u,h,recess),point(U,h,recess),point(U,H,recess),point(u,H,recess)),
                       uv if uv is not None else ((u/2,h/2),(U/2,h/2),(U/2,H/2),(u/2,H/2)))

        def rim(u,U,h,H):
            panel("Metal",u-.045,u+.025,h-.045,H+.045,-.035)
            panel("Metal",U-.025,U+.045,h-.045,H+.045,-.035)
            panel("Metal",u,U,h-.045,h+.025,-.035)
            panel("Metal",u,U,H-.025,H+.045,-.035)
            batch.quad(block,"Stone",(point(u-.09,h-.10,-.14),point(U+.09,h-.10,-.14),
                point(U+.09,h-.10,.18),point(u-.09,h-.10,.18)))
            # Window reveals make the facade read as solid masonry at glancing angles.
            for a, reverse in ((u,True),(U,False)):
                points=(point(a,h,0),point(a,H,0),point(a,H,.18),point(a,h,.18))
                batch.quad(block,wall,points[::-1] if reverse else points)

        bays = max(1, round(span/bay_width))
        step = span/bays
        for floor in range(floors):
            lo = 0 if floor == 0 else ground_floor+(floor-1)*floor_height
            hi = ground_floor if floor == 0 else lo+floor_height
            for bay in range(bays):
                a, b = bay*step, (bay+1)*step
                is_shop = floor == 0 and not backdrop and item.get("storefront", True)
                is_loading = family in ('works','depot') and floor==0 and side==0 and step>2.8
                u,U = a+(.18 if is_shop else window_inset), b-(.18 if is_shop else window_inset)
                h,H = lo+(.22 if is_shop else .06 if is_loading else sill), hi-(.62 if is_shop else .55)
                if U-u < .4 or H-h < .35:
                    panel(wall,a,b,lo,hi)
                    continue
                panel("Stone" if floor==0 else wall,a,b,lo,h)
                panel(wall,a,b,H,hi)
                panel(wall,a,u,h,H)
                panel(wall,U,b,h,H)
                rim(u,U,h,H)
                if is_shop:
                    tile = (index+bay+side)%4
                    tx,ty = (tile%2)*.5, (1-tile//2)*.5
                    room_depth=1.1
                    panel("Interior",u,U,h,H,room_depth,
                          ((tx+.008,ty+.008),(tx+.492,ty+.008),(tx+.492,ty+.492),(tx+.008,ty+.492)))
                    batch.quad(block,"Stone",(point(u,h,.18),point(U,h,.18),
                        point(U,h,room_depth),point(u,h,room_depth)))
                    batch.quad(block,"Plaster",(point(u,H,room_depth),point(U,H,room_depth),
                        point(U,H,.18),point(u,H,.18)))
                    batch.quad(block,"Plaster",(point(u,h,.18),point(u,h,room_depth),
                        point(u,H,room_depth),point(u,H,.18)))
                    batch.quad(block,"Plaster",(point(U,h,room_depth),point(U,h,.18),
                        point(U,H,.18),point(U,H,room_depth)))
                    panel("Metal",(u+U)/2-.028,(u+U)/2+.028,h,H,.22)
                    if bay%2==0:
                        panel("Signs",a+.18,b-.18,hi-.25,hi-.04,-.07,
                            ((tx+.008,ty+.008),(tx+.492,ty+.008),(tx+.492,ty+.492),(tx+.008,ty+.492)))
                    # Physical fabric awning, fascia and a restrained sign panel.
                    batch.quad(block,awning,(point(a+.04,H+.35,-.02),point(b-.04,H+.35,-.02),
                        point(b-.04,H+.17,-.67),point(a+.04,H+.17,-.67)))
                    panel(awning,a+.04,b-.04,H+.01,H+.17,-.67)
                elif is_loading:
                    panel('Metal',u,U,h,H,.15)
                    for seam in np.arange(h+.18,H,.23):
                        panel('Trim',u,U,seam,seam+.018,.13)
                else:
                    lit = (bay+floor*3+index+side)%7 == 0
                    panel("GlassLit" if lit else "Glass",u,U,h,H,.15)
                    panel("Metal",(u+U)/2-.022,(u+U)/2+.022,h,H,.13)
                    if (bay+index)%3 == 1:
                        for h0 in (h+.27,h+.48,h+.69):
                            panel("Trim",u,U,h0,h0+.025,.12)
            panel("Trim",0,span,hi-.08,hi+.025,-.055)
        panel("Stone",0,span,0,.16,-.04)
        panel("Trim",-.08,span+.08,height-.08,height+.18,-.10)
    batch.box(block,"Roof",(x1+.07,y1+.07,height-.06),(x2-.07,y2-.07,height+.04))
    if min(width,depth)>6:
        batch.box(block,"Metal",(x1+1.0,y1+1.0,height+.04),(x1+1.75,y1+1.65,height+.68))


def build(stage, manifest):
    mats = materials(stage, {})
    batch = Batch()
    family = manifest.get('districtFamily','boulevard')
    setback = FAMILIES.get(family,FAMILIES['boulevard'])[3]
    for index, item in enumerate(manifest["districtBuildings"]):
        building(batch, item, index, family)
    bounds = manifest.get("districtBounds")
    if bounds:
        # A coherent skyline closes the former empty horizon, with simple upper
        # floors sharing the same materials and no duplicated high-poly kit.
        for side in (-1, 1):
            for along_x in (True, False):
                first,last = (bounds["x1"],bounds["x2"]) if along_x else (bounds["z1"],bounds["z2"])
                limit = (bounds["z1"] if side<0 else bounds["z2"]) if along_x else (bounds["x1"] if side<0 else bounds["x2"])
                for i, along in enumerate(np.arange(first-8,last+8,15.5)):
                    x,z = (along,limit+side*setback) if along_x else (limit+side*setback,along)
                    floors = (2+i%2 if setback>=21 or family=='oldtown' else 3+i%3)
                    item = {"x1":float(x-7.3),"x2":float(x+7.3),"z1":float(z-5.5),"z2":float(z+5.5),
                            "height":3.5+(floors-1)*3.15,"floors":floors,"block":100+i+(0 if side<0 else 50)+(0 if along_x else 25)}
                    building(batch,item,100+i,family,backdrop=True)
    return batch.save(stage,mats)
