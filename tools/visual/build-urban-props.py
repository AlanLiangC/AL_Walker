"""Build clean, properly proportioned urban USD props & second tree species in Blender."""
import argparse
from importlib.machinery import SourceFileLoader
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector


def make_material(name, color, roughness=0.4, metallic=0.8, emission=None, emission_strength=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def build_streetlamp(street, target):
    """Build a crisp 4.7m architectural city streetlamp normalized to [0,1]^3."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    iron = make_material("StreetlampIron", (0.045, 0.050, 0.055), roughness=0.38, metallic=0.85)
    accent = make_material("StreetlampAccent", (0.085, 0.092, 0.098), roughness=0.30, metallic=0.90)
    glass = make_material("StreetlampEmissive", (1.0, 0.90, 0.72), roughness=0.14, metallic=0.0,
                          emission=(1.0, 0.72, 0.36), emission_strength=1.0)
    parts = []

    def cyl(name, loc, r1, r2, depth, verts, mat, rot=(0, 0, 0)):
        bpy.ops.mesh.primitive_cone_add(
            vertices=verts, radius1=r1, radius2=r2, depth=depth, location=loc, rotation=rot)
        obj = bpy.context.object
        obj.name = name
        obj.data.materials.append(mat)
        parts.append(obj)
        return obj

    # Stepped cast-iron plinth & decorative collar (0.0 -> 0.92m)
    cyl("PlinthBase", (0, 0, 0.06), 0.165, 0.155, 0.12, 12, iron)
    cyl("PlinthBody", (0, 0, 0.44), 0.132, 0.102, 0.68, 12, iron)
    cyl("PlinthCollar", (0, 0, 0.82), 0.118, 0.075, 0.14, 16, accent)
    # Tapered main pole (0.85 -> 4.55m)
    cyl("PoleShaft", (0, 0, 2.70), 0.066, 0.044, 3.70, 16, iron)
    cyl("TopCollar", (0, 0, 4.46), 0.068, 0.058, 0.10, 16, accent)
    cyl("Finial", (0, 0, 4.62), 0.046, 0.008, 0.22, 12, accent)

    # Curved cantilever arm extending toward +Y (which maps to street side -Z in CityNav)
    # Use 6 smooth tubular segments arcing up and out to y=+0.56, z=4.56
    arm_pts = [
        (0.0, 0.00, 4.30),
        (0.0, 0.12, 4.44),
        (0.0, 0.26, 4.54),
        (0.0, 0.40, 4.59),
        (0.0, 0.54, 4.58),
    ]
    for idx in range(len(arm_pts) - 1):
        p0, p1 = Vector(arm_pts[idx]), Vector(arm_pts[idx + 1])
        mid = (p0 + p1) * 0.5
        d = p1 - p0
        length = d.length
        quat = Vector((0, 0, 1)).rotation_difference(d.normalized())
        bpy.ops.mesh.primitive_cylinder_add(vertices=10, radius=0.024, depth=length + 0.02, location=mid)
        seg = bpy.context.object
        seg.name = f"Arm{idx}"
        seg.rotation_euler = quat.to_euler()
        seg.data.materials.append(iron)
        parts.append(seg)

    # Decorative diagonal brace under arm
    b0, b1 = Vector((0, 0.02, 4.02)), Vector((0, 0.30, 4.52))
    bm = (b0 + b1) * 0.5
    bd = b1 - b0
    bpy.ops.mesh.primitive_cylinder_add(vertices=8, radius=0.014, depth=bd.length, location=bm)
    brace = bpy.context.object
    brace.name = "ArmBrace"
    brace.rotation_euler = Vector((0, 0, 1)).rotation_difference(bd.normalized()).to_euler()
    brace.data.materials.append(accent)
    parts.append(brace)

    # Architectural luminaire hood & glowing diffuser lens at (0, 0.56, 4.48)
    cyl("HoodCap", (0, 0.56, 4.58), 0.20, 0.06, 0.08, 16, iron)
    cyl("HoodRim", (0, 0.56, 4.52), 0.22, 0.20, 0.05, 16, accent)
    cyl("Diffuser", (0, 0.56, 4.45), 0.145, 0.185, 0.11, 16, glass)

    return street.export(target / "streetlamp.usdc", parts)


def build_model_asset(street, source, target, name, out_name, max_tris=14000, clear_alpha=False, keep=None):
    loaded = street.load(source, name)
    objs = [obj for obj_name, obj in loaded.items() if keep is None or keep(obj_name)]
    street.choose(objs)
    if len(objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.object
    obj.data.calc_loop_triangles()
    tri_count = len(obj.data.loop_triangles)
    if tri_count > max_tris:
        mod = obj.modifiers.new("LOD", "DECIMATE")
        mod.ratio = max_tris / tri_count
        bpy.ops.object.modifier_apply(modifier=mod.name)
    if clear_alpha:
        for mat in obj.data.materials:
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            if bsdf and "Alpha" in bsdf.inputs:
                alpha = bsdf.inputs["Alpha"]
                for link in list(alpha.links):
                    mat.node_tree.links.remove(link)
                alpha.default_value = 1.0
    return street.export(target / out_name, [obj])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(".eden/streets/source/urban"))
    parser.add_argument("--target", type=Path, default=Path("assets/visual/urban-kit"))
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    source = args.source.resolve()
    target = args.target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    street = SourceFileLoader("street_build", str(Path(__file__).with_name("build-street-kit.py"))).load_module()

    info = {}
    info["streetlamp"] = build_streetlamp(street, target) | {"file": "streetlamp.usdc"}
    if (source / "island_tree_02/island_tree_02_1k.gltf").is_file():
        info["tree2_base"] = build_model_asset(street, source, target, "island_tree_02", "tree-base-2.usdc",
                                               max_tris=35000, clear_alpha=True) | {"file": "tree-base-2.usdc"}
    if (source / "fire_hydrant/fire_hydrant_1k.gltf").is_file():
        info["hydrant"] = build_model_asset(street, source, target, "fire_hydrant", "hydrant.usdc",
                                            max_tris=5000, keep=lambda n: not n.endswith("_aged")) | {"file": "hydrant.usdc"}
    if (source / "fern_02/fern_02_1k.gltf").is_file():
        info["fern"] = build_model_asset(street, source, target, "fern_02", "fern.usdc",
                                         max_tris=4000, keep=lambda n: n == "fern_02_b") | {"file": "fern.usdc"}
    if (source / "exterior_aircon_unit/exterior_aircon_unit_1k.gltf").is_file():
        info["ac_unit"] = build_model_asset(street, source, target, "exterior_aircon_unit", "ac-unit.usdc",
                                            max_tris=4000, keep=lambda n: n == "exterior_aircon_unit") | {"file": "ac-unit.usdc"}

    manifest_path = target / "props-manifest.json"
    manifest_path.write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info, indent=2), flush=True)


if __name__ == "__main__":
    main()
