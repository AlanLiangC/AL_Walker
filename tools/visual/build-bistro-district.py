"""Export the ORCA Bistro exterior and sample its ground and collision geometry."""
import argparse
import base64
import json
from pathlib import Path
import struct
import sys

import bpy
from mathutils import Vector
import numpy as np


ORIGIN = (-28.0, -34.0)
STEP = .30
SIZE = (232, 230)


def ground_triangles(obj, materials):
    if not any(name.startswith("pavement") for name in materials):
        return
    obj.data.calc_loop_triangles()
    vertices = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
    obj.data.vertices.foreach_get("co", vertices.ravel())
    transform = np.array(obj.matrix_world)
    coords = vertices @ transform[:3, :3].T + transform[:3, 3]
    coords[:, 1] *= -1
    for tri in obj.data.loop_triangles:
        material = materials[tri.material_index]
        if material.startswith("pavement"):
            kind = 1 if "ground_wet" in material else 3 if "curbstones" in material else 2
            yield kind, coords[list(tri.vertices)]


def raster_ground(objects):
    elevations = np.zeros(SIZE[::-1], dtype=np.float32)
    surfaces = np.zeros(SIZE[::-1], dtype=np.uint8)
    origin = np.array(ORIGIN)
    for obj in objects:
        names = [mat.name.lower() if mat else "" for mat in obj.data.materials]
        for kind, triangle in ground_triangles(obj, names):
            grid = (triangle[:, :2] - origin) / STEP
            low = np.maximum(0, np.ceil(grid.min(axis=0))).astype(int)
            high = np.minimum(np.array(SIZE)-1, np.floor(grid.max(axis=0))).astype(int)
            if np.any(high < low):
                continue
            uv = (grid[1:] - grid[0]).T
            if abs(np.linalg.det(uv)) < 1e-6:
                continue
            z, x = np.mgrid[low[1]:high[1]+1, low[0]:high[0]+1]
            pts = np.stack((x, z), axis=-1) - grid[0]
            weights = pts @ np.linalg.inv(uv).T
            value = triangle[0, 2] + weights @ (triangle[1:, 2] - triangle[0, 2])
            inside = (weights.min(axis=-1) >= -1e-5) & (weights.sum(axis=-1) <= 1.00001)
            top = inside & (value > elevations[z, x])
            elevations[z[top], x[top]] = value[top]
            surfaces[z[top], x[top]] = kind
    return elevations, surfaces


def obstacles(objects):
    kinds = {
        "sidewalkbarrier": "barrier", "streetpivot": "pole", "streetlight": "pole",
        "chair": "bench", "table": "bench", "trash": "bin", "fence": "barrier",
        "plantpot": "planter", "hedge": "planter", "building": "building",
    }
    result = {}
    for obj in objects:
        name = obj.name.lower()
        kind = next((kind for tag, kind in kinds.items() if tag in name), None)
        if not kind:
            continue
        points = np.array([obj.matrix_world @ Vector(point) for point in obj.bound_box])
        minimum, maximum = points.min(axis=0), points.max(axis=0)
        sizes = maximum - minimum
        if (minimum[2] > .83 or maximum[2] < .65 or min(sizes[:2]) < .07 or max(sizes[:2]) > 12
                or maximum[0] < ORIGIN[0] or minimum[0] > ORIGIN[0]+SIZE[0]*STEP
                or -minimum[1] < ORIGIN[1] or -maximum[1] > ORIGIN[1]+SIZE[1]*STEP):
            continue
        row = [minimum[0], -maximum[1], maximum[0], -minimum[1], minimum[2], sizes[2]]
        vertices = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
        obj.data.vertices.foreach_get("co", vertices.ravel())
        transform = np.array(obj.matrix_world)
        coords = vertices @ transform[:3, :3].T + transform[:3, 3]
        low = coords[coords[:, 2] <= min(1.3, minimum[2] + 1.05)]
        hull = convex_outline(low[:, (0, 1)] * [1, -1])
        key = (*[round(v, 3) for v in row], kind)
        result[key] = hull
    return [[*row, result[row]] for row in sorted(result)]


def convex_outline(points):
    points = sorted(set(map(tuple, np.round(points, 3).tolist())))
    if len(points) < 3:
        return []

    def half(items):
        outline = []
        for c in items:
            while len(outline) > 1:
                a, b = outline[-2:]
                if (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0]) > 1e-6:
                    break
                outline.pop()
            outline.append(c)
        return outline[:-1]

    hull = half(points) + half(reversed(points))
    return hull if len(hull) >= 3 else []


def pad_constant_normals(directory):
    for path in directory.glob("*.dds"):
        data = bytearray(path.read_bytes())
        height, width = struct.unpack_from("<II", data, 12)
        if (height, width) != (1, 1) or data[84:88] != b"ATI2":
            continue
        # BC5 already stores one 4-by-4 block, including for a single texel texture.
        struct.pack_into("<II", data, 12, 4, 4)
        staging = path.with_suffix(".dds.part")
        staging.write_bytes(data)
        staging.replace(path)


def export(source, stage, nav, nav_only):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source), import_pack_images=False)
    bpy.ops.object.select_all(action="DESELECT")
    objects = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    for obj in objects:
        obj.select_set(True)
    height, surface = raster_ground(objects)
    def pack(values):
        return base64.b64encode(values.astype("uint8").tobytes()).decode()
    data = {"origin": ORIGIN, "step": STEP, "size": SIZE, "elevationScale": 250,
            "heights": pack(np.round(height*250).clip(0, 255)), "surfaces": pack(surface),
            "obstacles": obstacles(objects)}
    nav.parent.mkdir(parents=True, exist_ok=True)
    nav.write_text("// Generated by tools/visual/build-bistro-district.py.\nexport default "
                   + json.dumps(data, separators=(",", ":")) + ";\n")
    if nav_only:
        return
    # Downsample each source map once. All objects still share the resulting textures.
    for image in bpy.data.images:
        largest = max(image.size)
        if largest > 1024:
            image.scale(*[max(4, round(n * 1024/largest)) for n in image.size])
            image.pack()
    stage.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.usd_export(
        filepath=str(stage), selected_objects_only=True, export_materials=True, root_prim_path="/Asset",
        export_cameras=False, export_lights=False, generate_preview_surface=True, export_textures=True,
        relative_paths=True, export_animation=False,
    )
    pad_constant_normals(stage.parent / "textures")
    print(f"{len(objects)} meshes, {np.count_nonzero(surface)} mapped ground cells, "
          f"{len(data['obstacles'])} colliders", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("stage", type=Path)
    parser.add_argument("nav", type=Path)
    parser.add_argument("--nav-only", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    export(args.source.resolve(), args.stage.resolve(), args.nav.resolve(), args.nav_only)
