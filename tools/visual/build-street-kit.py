"""Assemble and export reusable OpenUSD street assets using Blender in background mode."""
import argparse
import json
import math
from pathlib import Path
from shutil import copy2
import sys

import bpy
from mathutils import Matrix, Vector


def load(source, name, quality="1k"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source / name / f"{name}_{quality}.gltf"), import_pack_images=False)
    return {obj.name: obj for obj in bpy.context.scene.objects if obj.type == "MESH"}


def box(name, center, sizes, material):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.scale = sizes
    obj.data.materials.append(material)
    return obj


def material(name, value, roughness):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    surface = mat.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (*value, 1)
    surface.inputs["Roughness"].default_value = roughness
    return mat


def choose(objects):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def export(target, parts):
    choose(parts)
    parts[0].data = parts[0].data.copy()
    bpy.ops.object.join()
    mesh = bpy.context.object
    mesh.name = target.stem
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    low = Vector(tuple(min(point[i] for point in mesh.bound_box) for i in range(3)))
    high = Vector(tuple(max(point[i] for point in mesh.bound_box) for i in range(3)))
    size = high - low
    assert min(size) > 0, target
    mesh.data.transform(Matrix.Diagonal((*[1 / n for n in size], 1)) @ Matrix.Translation(-low))
    mesh.data.update()
    bpy.ops.wm.usd_export(
        filepath=str(target), selected_objects_only=True, export_materials=True, root_prim_path="/Asset",
        export_cameras=False, export_lights=False, generate_preview_surface=True, export_textures=True,
        relative_paths=True, overwrite_textures=False,
    )
    mesh.data.calc_loop_triangles()
    return {"dimensions": list(size), "triangles": len(mesh.data.loop_triangles)}


def apartment(source, target, *, bays, levels, variant):
    modules = load(source, "modular_urban_apartments_facade", "2k")
    parts = []

    def part(name, transform):
        original = modules[name]
        obj = bpy.data.objects.new(name, original.data)
        bpy.context.collection.objects.link(obj)
        obj.matrix_world = transform
        parts.append(obj)

    span = 3
    width, depth = (n * span for n in bays)
    height = levels * span
    plinth = .28
    sides = ((0, 0, bays[0]), (width, 0, bays[1]), (width, depth, bays[0]), (0, depth, bays[1]))
    for orientation, (x, y, count) in enumerate(sides):
        side = Matrix.Translation((x, y, plinth)) @ Matrix.Rotation(orientation * math.pi / 2, 4, "Z")
        for bay in range(count):
            base = side @ Matrix.Translation((span * (bay + 1), 0, 0))
            for floor in range(levels):
                if floor == 0 and orientation < 2 and bay == count // 2:
                    module = "door_centered_large_01"
                else:
                    family = ("centered_large", "centered_double", "centered_small")[(variant + floor + orientation + bay) % 3]
                    module = f"window_{family}_01"
                pose = base @ Matrix.Translation((0, 0, span * floor))
                part(f"wall_{module}", pose)
                part(module, pose)
                if floor and (floor == 1 or variant == 1):
                    part("cornice_standard_standard_01", pose)
            part("base_standard_01", base @ Matrix.Translation((0, 0, -plinth - .36)))
            part("crown_standard_standard_01", base @ Matrix.Translation((0, 0, height)))

    roof = material("Weathered zinc roof", (.104, .117, .124), .73)
    recesses = material("Interior shadow behind glazing", (.036, .032, .027), .92)
    parts.append(box("Roof slab", (width/2, depth/2, height+plinth+.17), (width, depth, .32), roof))
    parts.append(box("Interior", (width/2, depth/2, height/2), (width-.56, depth-.56, height), recesses))
    for x, y in ((width*.26, depth*.32), (width*.68, depth*.66)):
        parts.append(box("Roof exhaust", (x, y, height + .64), (.72, .55, .74), roof))
        parts.append(box("Weather cap", (x, y, height+1.03), (.82, .65, .12), roof))
    return export(target, parts)


def prop(source, target, model, keep=lambda name: True):
    meshes = [obj for name, obj in load(source, model).items() if keep(name)]
    return export(target, meshes)


def tree(source, target):
    objects = load(source, "tree_small_02")
    obj, = objects.values()
    choose([obj])
    # Collapse flat leaf subdivisions before simplifying branches and tapered edges.
    modifier = obj.modifiers.new("Planar leaf simplification", "DECIMATE")
    modifier.decimate_type = "DISSOLVE"
    modifier.angle_limit = .09
    modifier.delimit = {"MATERIAL", "UV"}
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    obj.data.calc_loop_triangles()
    if len(obj.data.loop_triangles) > 55_000:
        modifier = obj.modifiers.new("Street tree LOD", "DECIMATE")
        modifier.ratio = 55_000 / len(obj.data.loop_triangles)
        bpy.ops.object.modifier_apply(modifier=modifier.name)
    for mat in obj.data.materials:
        surface = mat.node_tree.nodes.get("Principled BSDF")
        alpha = surface.inputs["Alpha"]
        # The supplied glTF leaves are individual geometry with an RGB texture.
        for link in list(alpha.links):
            mat.node_tree.links.remove(link)
        alpha.default_value = 1
    return export(target, [obj])


def build(source, target):
    target.mkdir(parents=True, exist_ok=True)
    assets = {}

    def save(name, create):
        filename = f"{name}.usdc"
        assets[name] = create(target / filename) | {"file": filename}
        print("CityNav street asset", name, assets[name], flush=True)

    save("apartments", lambda p: apartment(source, p, bays=(2, 2), levels=3, variant=0))
    save("corner-apartments", lambda p: apartment(source, p, bays=(3, 2), levels=4, variant=1))
    save("rowhouses", lambda p: apartment(source, p, bays=(3, 2), levels=2, variant=2))
    save("tree", lambda p: tree(source, p))
    save("bench", lambda p: prop(source, p, "modular_street_seating",
                                lambda n: n not in {"seat_bench", "suspended_support_02"} and not n.startswith("connector_")))
    save("bin", lambda p: prop(source, p, "metal_trash_can", lambda n: "_rust" not in n))
    save("lamp", lambda p: prop(source, p, "street_lamp_02"))
    save("planter", lambda p: prop(source, p, "potted_plant_02"))
    (target / "surfaces").mkdir(exist_ok=True)
    for path in (source / "surfaces").glob("*.jpg"):
        copy2(path, target / "surfaces" / path.name)
    (target / "skies").mkdir(exist_ok=True)
    for path in (source / "skies").glob("*.hdr"):
        copy2(path, target / "skies" / path.name)
    (target / "manifest.json").write_text(json.dumps(assets, indent=2) + "\n")
    for path in target.rglob("*"):
        if path.is_file():
            path.chmod(0o644)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    build(args.source.resolve(), args.target.resolve())
