"""Normalize a textured building to a unit box and package it as OpenUSD."""
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector
import numpy as np


def convert(source, target):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source), import_pack_images=False)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if not meshes:
        raise ValueError("The supplied asset does not contain a mesh")
    initial = {obj: obj.matrix_world.copy() for obj in meshes}
    minimum = np.full(3, np.inf)
    maximum = np.full(3, -np.inf)
    for obj in meshes:
        vertices = np.empty(len(obj.data.vertices)*3, dtype=np.float32)
        obj.data.vertices.foreach_get("co", vertices)
        basis = np.array(initial[obj])
        points = vertices.reshape(-1,3) @ basis[:3,:3].T + basis[:3,3]
        minimum = np.minimum(minimum, points.min(axis=0))
        maximum = np.maximum(maximum, points.max(axis=0))
    sizes = maximum - minimum
    if np.any(sizes < 1e-7):
        raise ValueError("The building must have nonzero extent on all three axes")
    normal = Matrix.Diagonal((*tuple(1 / sizes), 1)) @ Matrix.Translation(-Vector(minimum))
    for obj in meshes:
        obj.data = obj.data.copy()
        obj.data.transform(normal @ initial[obj])
        obj.parent = None
        obj.matrix_world = Matrix.Identity(4)
        obj.select_set(True)
    for image in bpy.data.images:
        largest = max(image.size)
        if largest and (largest > 1024 or min(image.size) < 4):
            scale = min(1, 1024/largest)
            image.scale(*[max(4, round(scale*size)) for size in image.size])
            image.pack()
    target.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.usd_export(
        filepath=str(target), selected_objects_only=True, export_materials=True,
        export_cameras=False, export_lights=False, root_prim_path="/Building",
        generate_preview_surface=True, export_textures=True, relative_paths=True,
    )
    print(f"{len(meshes)} meshes from {source.name}, native bounds {tuple(sizes)}")


if __name__ == "__main__":
    source, target = map(Path, sys.argv[sys.argv.index("--") + 1:])
    convert(source.resolve(), target.resolve())
