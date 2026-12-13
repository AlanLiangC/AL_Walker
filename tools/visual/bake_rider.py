"""Blender bake for a Rocketbox commuter with a 2:1 gear ratio.

Rig space faces -Y. Each pose is exported in the bicycle's metric +Y frame.
The foot targets are the actual pedals. Nothing advances on a wall clock.
"""

import math
from pathlib import Path
import runpy

import bpy
from mathutils import Matrix, Vector


def bake(rig, mesh, target, scale):
    kit = runpy.run_path(str(Path(__file__).with_name("build-urban-props.py")))
    parts = kit["build_cyclist"](None, target, frame_only=True)
    metal = bpy.data.materials["CyclistRim"]
    rubber = bpy.data.materials["CyclistTire"]
    finish = bpy.data.materials["CyclistHelmet"]
    tube, box, sphere = (kit["add_" + name] for name in ("tube", "box", "sphere"))
    for s in (-1, 1):
        tube(
            parts,
            "Grip",
            (s * 0.175, 0.26, 0.95),
            (s * 0.284, 0.26, 0.95),
            0.021,
            10,
            rubber,
        )
        tube(
            parts,
            "Chain",
            (0.07, -0.56, 0.34 + s * 0.035),
            (0.07, -0.06, 0.34 + s * 0.093),
            0.006,
            6,
            rubber,
        )
    kit["add_cyl"](
        parts,
        "Gears",
        (0.065, -0.06, 0.34),
        0.092,
        0.092,
        0.016,
        24,
        metal,
        rot=(0, math.pi / 2, 0),
    )
    bpy.context.view_layer.update()
    wheels = [
        (o, o.matrix_world.copy(), 0.56 if o.location.y > 0 else -0.56)
        for o in parts
        if o.name.startswith(("Wheel_", "Rim_", "Spoke_", "Hub_"))
    ]
    bones = rig.pose.bones
    update = bpy.context.view_layer.update
    rest = {b.name: b.matrix_basis.copy() for b in bones}
    hip = Vector((0, 0.204, 1.022))

    def world(name):
        return rig.matrix_world @ bones["Bip01 " + name].head

    def rotate(name, matrix):
        bone = bones["Bip01 " + name]
        before = rig.matrix_world @ bone.matrix
        if not isinstance(matrix, Matrix):
            matrix = matrix.to_matrix()
        rotated = matrix.to_4x4() @ before
        rotated.translation = before.translation
        bone.matrix = rig.matrix_world.inverted() @ rotated
        update()

    def limb(side, names, goal, pole):
        a, b, c = (side + " " + name for name in names)
        root = world(a)
        vector = (Vector(goal) - hip) / scale + world("Pelvis") - root
        length = vector.length
        axis = vector.normalized()
        upper, lower = world(b) - root, world(c) - world(b)
        proj = (length**2 + upper.length_squared - lower.length_squared) / (2 * length)
        offset = math.sqrt(max(0, upper.length_squared - proj**2))
        bend = Vector(pole)
        midpoint = axis * proj + (bend - axis * axis.dot(bend)).normalized() * offset
        rotate(a, upper.rotation_difference(midpoint))
        rotate(b, (world(c) - world(b)).rotation_difference(vector - midpoint))

    outputs = []
    for i in range(24):
        for bone in bones:
            bone.matrix_basis = rest[bone.name]
        update()
        rotate("Spine", Matrix.Rotation(math.radians(33), 4, "X"))
        rotate("Neck", Matrix.Rotation(math.radians(-24), 4, "X"))
        t = i * math.tau / 24
        moving = []
        for side, s in (("L", 1), ("R", -1)):
            crank = Vector(
                (
                    -s * 0.116,
                    -0.06 + s * 0.162 * math.sin(t),
                    0.34 + s * 0.162 * math.cos(t),
                )
            )
            tube(
                moving,
                "Crank",
                (-s * 0.082, -0.06, 0.34),
                (-s * 0.082, crank.y, crank.z),
                0.012,
                8,
                metal,
            )
            box(moving, "Pedal", crank, (0.108, 0.082, 0.024), rubber)
            foot = bones["Bip01 " + side + " Foot"]
            level = (rig.matrix_world @ foot.matrix).to_3x3()
            limb(
                side,
                ("Thigh", "Calf", "Foot"),
                (s * 0.118, -crank.y + 0.086, crank.z + 0.11),
                (s * 0.105, -1, 0),
            )
            rotate(
                side + " Foot",
                level @ (rig.matrix_world @ foot.matrix).to_3x3().inverted(),
            )
            limb(
                side,
                ("UpperArm", "Forearm", "Hand"),
                (s * 0.225, -0.22, 1.002),
                (s * 0.44, 0.25, -1),
            )
            rotate(
                side + " Hand",
                (world(side + " Hand") - world(side + " Forearm")).rotation_difference(
                    Vector((0, -0.06, -0.075))
                ),
            )
        for wheel, base, y in wheels:
            center = Vector((0, y, 0.338))
            wheel.matrix_world = (
                Matrix.Translation(center)
                @ Matrix.Rotation(-2 * t, 4, "X")
                @ Matrix.Translation(-center)
                @ base
            )
        center = hip + (world("Head") - world("Pelvis")) * scale
        center = Vector((-center.x, -center.y + 0.035, center.z + 0.146))
        sphere(
            moving, "Shell", center, (0.119, 0.153, 0.080), finish, segs=20, rings=10
        )
        for dx in (-0.062, 0, 0.062):
            sphere(
                moving,
                "Vent",
                center + Vector((dx, 0, 0.077 - dx * dx * 3.3)),
                (0.012, 0.060, 0.007),
                rubber,
                segs=12,
                rings=6,
            )
        update()
        deps = bpy.context.evaluated_depsgraph_get()
        rider = bpy.data.meshes.new_from_object(
            mesh.evaluated_get(deps), depsgraph=deps
        )
        rider.transform(
            Matrix.Rotation(math.pi, 4, "Z")
            @ Matrix.Translation(hip)
            @ Matrix.Scale(scale, 4)
            @ Matrix.Translation(-world("Pelvis"))
            @ mesh.matrix_world
        )
        anchor = bpy.data.objects.new(f"P{i}", None)
        body = bpy.data.objects.new(f"PersonMesh{i}", rider)
        collection = bpy.context.collection.objects
        collection.link(anchor)
        collection.link(body)
        body.parent = anchor
        bpy.ops.object.select_all(action="DESELECT")
        for part in parts + moving:
            clone = part.copy()
            clone.data = part.data.copy()
            collection.link(clone)
            clone.select_set(True)
        active = bpy.context.selected_objects[0]
        bpy.context.view_layer.objects.active = active
        bpy.ops.object.join()
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        active.name = f"Cycle{i}"
        active.parent = anchor
        outputs.extend((anchor, body, active))
        for part in moving:
            bpy.data.objects.remove(part, do_unlink=True)
    bpy.ops.object.select_all(action="DESELECT")
    for ob in outputs:
        ob.select_set(True)
    bpy.context.view_layer.objects.active = outputs[1]
    bpy.ops.wm.usd_export(
        filepath=str(target / "commuter.usdc"),
        selected_objects_only=True,
        root_prim_path="/Person",
        export_materials=True,
        export_textures=True,
        relative_paths=True,
        export_armatures=False,
        overwrite_textures=False,
    )
