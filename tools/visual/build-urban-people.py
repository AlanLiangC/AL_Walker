"""Bake MIT Rocketbox walk cycles to 24 deterministic shared USD poses and conversational gestures.

Run in Blender. Traffic still supplies identity, position, heading and progress;
there are no independently ticking animation actors in the simulation.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import bpy
from mathutils import Matrix, Quaternion, Vector
import runpy

AVATARS = (
    ("m", "Male_Adult_01", "m-walker.usdc", 1.79),
    ("f", "Female_Adult_01", "f-walker.usdc", 1.66),
    ("m", "Male_Adult_02", "m2-walker.usdc", 1.83),
    ("f", "Female_Adult_02", "f2-walker.usdc", 1.69),
    ("m", "Male_Adult_04", "m3-walker.usdc", 1.75),
    ("f", "Female_Adult_04", "f3-walker.usdc", 1.64),
    ("m", "Male_Adult_07", "m4-walker.usdc", 1.81),
    ("f", "Female_Adult_07", "f4-walker.usdc", 1.71),
    ("m", "Male_Adult_06", "m5-walker.usdc", 1.77),
    ("f", "Female_Adult_03", "f5-walker.usdc", 1.68),
    ("m", "Male_Adult_08", "m6-walker.usdc", 1.80),
    ("f", "Female_Adult_09", "f6-walker.usdc", 1.70),
    ("m", "Male_Adult_12", "m7-walker.usdc", 1.78),
    ("f", "Female_Adult_12", "f7-walker.usdc", 1.62),
    ("m", "Male_Adult_17", "m8-walker.usdc", 1.82),
    ("f", "Female_Adult_14", "f8-walker.usdc", 1.72),
)


def person(source, target, sex, name, filename, target_height):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    folder = source / 'Assets/Avatars/Adults' / name
    fbx_path = folder / 'Export' / (name + '.fbx')
    if not fbx_path.is_file():
        fbx_path = next((folder / 'Export').glob('*.fbx'))
    bpy.ops.import_scene.fbx(filepath=str(fbx_path))
    rig = next(o for o in bpy.context.scene.objects if o.type == 'ARMATURE')
    mesh = next(o for o in bpy.context.scene.objects if o.type == 'MESH')
    rig.name = 'AvatarRig'
    extend = name in {row[1] for row in AVATARS[8:]}
    tex_dir = folder / 'Textures'
    available_tex = {p.name.lower(): p for p in tex_dir.glob('*')} if tex_dir.is_dir() else {}

    def find_tex(mat_name, suffix):
        prefix, part = (mat_name.split('_', 1) if '_' in mat_name else ('', mat_name))
        candidates = [
            f"{prefix}_{part}_{suffix}.tga",
            f"{mat_name}_{suffix}.tga",
            f"{prefix}_{part}_{suffix}.png",
            f"{mat_name}_{suffix}.png",
        ]
        for c in candidates:
            hit = available_tex.get(c.lower())
            if hit:
                return hit
        for lname, path in available_tex.items():
            if part.lower() in lname and f"_{suffix}." in lname:
                return path
        return None

    for mat in mesh.data.materials:
        nodes = mat.node_tree.nodes
        surface = nodes.get('Principled BSDF')
        for node in list(nodes):
            if node.type not in ('BSDF_PRINCIPLED', 'OUTPUT_MATERIAL'):
                nodes.remove(node)
        surface.inputs['Metallic'].default_value = 0
        part = mat.name.split('_', 1)[1] if '_' in mat.name else mat.name
        surface.inputs['Roughness'].default_value = 0.52 if 'head' in part.lower() or 'skin' in part.lower() else 0.72
        color_path = find_tex(mat.name, 'color')
        if color_path and color_path.is_file():
            image = bpy.data.images.load(str(color_path), check_existing=False)
            if extend:
                size = 512 if 'opacity' in part.lower() else 1024
                image.scale(size, size)
            image.pack()
            (target / 'textures').mkdir(exist_ok=True)
            out_name = f"{name}_{color_path.stem}.png"
            image.filepath_raw = str(target / 'textures' / out_name)
            image.file_format = 'PNG'
            image.save()
            texture = nodes.new('ShaderNodeTexImage')
            texture.image = image
            mat.node_tree.links.new(texture.outputs['Color'], surface.inputs['Base Color'])
            if 'opacity' in part.lower():
                mat.node_tree.links.new(texture.outputs['Alpha'], surface.inputs['Alpha'])
                mat.surface_render_method = 'DITHERED'
        normal_path = find_tex(mat.name, 'normal')
        if normal_path and normal_path.is_file():
            normal = nodes.new('ShaderNodeTexImage')
            normal.image = bpy.data.images.load(str(normal_path), check_existing=False)
            normal.image.colorspace_settings.name = 'Non-Color'
            if extend:
                normal.image.scale(512, 512)
            normal.image.pack()
            out_name = f"{name}_{normal_path.stem}.png"
            normal.image.filepath_raw = str(target / 'textures' / out_name)
            normal.image.file_format = 'PNG'
            normal.image.save()
            mapping = nodes.new('ShaderNodeNormalMap')
            mapping.inputs['Strength'].default_value = 0.65
            mat.node_tree.links.new(normal.outputs['Color'], mapping.inputs['Color'])
            mat.node_tree.links.new(mapping.outputs['Normal'], surface.inputs['Normal'])
    def apply_world_rot(bone_name, axis, angle_deg):
        pb = rig.pose.bones.get(bone_name)
        if pb is None:
            return
        q_world = Quaternion(Vector(axis), math.radians(angle_deg))
        # Convert world-space delta rotation into pose-bone local rotation
        m_world = rig.matrix_world @ pb.matrix
        rot_new = q_world.to_matrix().to_4x4() @ m_world.to_3x3().to_4x4()
        m_new = Matrix.Translation(m_world.translation) @ rot_new
        pb.matrix = rig.matrix_world.inverted() @ m_new
        bpy.context.view_layer.update()

    # Build Pose 0 (standing idle) directly from the clean upright rest rig:
    # straight grounded legs, zero knee bend, relaxed lowered arms beside hips.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    apply_world_rot('Bip01 L Clavicle', (0, 1, 0), 6.0)
    apply_world_rot('Bip01 R Clavicle', (0, 1, 0), -6.0)
    apply_world_rot('Bip01 L UpperArm', (0, 1, 0), 33.0)
    apply_world_rot('Bip01 R UpperArm', (0, 1, 0), -33.0)
    apply_world_rot('Bip01 L UpperArm', (1, 0, 0), -4.0)
    apply_world_rot('Bip01 R UpperArm', (1, 0, 0), -4.0)
    apply_world_rot('Bip01 L Forearm', (1, 0, 0), -10.0)
    apply_world_rot('Bip01 R Forearm', (1, 0, 0), -10.0)
    apply_world_rot('Bip01 L Forearm', (0, 1, 0), 4.0)
    apply_world_rot('Bip01 R Forearm', (0, 1, 0), -4.0)
    bpy.context.view_layer.update()

    def capture_pose(pose_idx, ref_height):
        evaluated = mesh.evaluated_get(depsgraph)
        data = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
        pelvis = rig.matrix_world @ rig.pose.bones['Bip01 Pelvis'].matrix.translation
        world = [mesh.matrix_world @ v.co for v in data.vertices]
        data.transform(mesh.matrix_world)
        ground = min(v.z for v in world)
        h = (max(v.z for v in world) - ground) if ref_height is None else ref_height
        scale = target_height / h
        for v, p in zip(data.vertices, world):
            v.co = Vector(((p.x - pelvis.x) * scale, (p.y - pelvis.y) * scale, (p.z - ground) * scale))
        data.update()
        anchor = bpy.data.objects.new('P' + str(pose_idx), None)
        bpy.context.collection.objects.link(anchor)
        obj = bpy.data.objects.new('PersonMesh' + str(pose_idx), data)
        bpy.context.collection.objects.link(obj)
        obj.parent = anchor
        obj.rotation_euler.z = math.pi
        return h, anchor, obj

    parts = []
    height, a0, o0 = capture_pose(0, None)
    parts.extend((a0, o0))

    if extend:
        # Each speaker has a dominant hand. Keep pelvis and feet planted, and
        # rotate the clavicle, elbow and head in the authored world-space rig.
        idle = {b.name: b.matrix_basis.copy() for b in rig.pose.bones}
        side = 'L' if (int(name[-2:]) + int(sex == 'm')) % 2 else 'R'
        sign = 1 if side == 'L' else -1
        for phase in range(12):
            for b in rig.pose.bones:
                b.matrix_basis = idle[b.name]
            bpy.context.view_layer.update()
            t = math.tau * phase / 12
            accent = math.sin(t) + .26 * math.sin(2*t)
            apply_world_rot('Bip01 Spine1', (0, 0, 1), sign * (4 + 3 * math.cos(t)))
            apply_world_rot('Bip01 Head', (1, 0, 0), 3.5 * math.sin(2*t - .4))
            apply_world_rot('Bip01 Head', (0, 0, 1), 7 * math.cos(t))
            apply_world_rot(f'Bip01 {side} UpperArm', (1, 0, 0), -12 - 6 * accent)
            apply_world_rot(f'Bip01 {side} Forearm', (1, 0, 0), -67 - 17 * accent)
            apply_world_rot(f'Bip01 {side} Forearm', (0, 0, 1), -sign * (22 + 12 * math.cos(t)))
            apply_world_rot(f'Bip01 {side} Hand', (0, 1, 0), sign * (25 + 15 * math.sin(t)))
            _, anchor, obj = capture_pose(25 + phase, height)
            parts.extend((anchor, obj))
    # Reset pose bone transforms before attaching walk cycle retargeting constraints
    for bone in rig.pose.bones:
        bone.matrix_basis.identity()
    bpy.context.view_layer.update()

    bpy.ops.import_scene.fbx(filepath=str(source / 'Assets/Animations/all_animations_max_motextr_xy' /
                                         (sex + '_walk_neutral.max.fbx')))
    animated = next(o for o in bpy.context.scene.objects if o.type == 'ARMATURE' and o != rig and o.animation_data and o.animation_data.action)
    action = animated.animation_data.action
    rig.animation_data_clear()
    for bone in rig.pose.bones:
        if bone.name in animated.pose.bones:
            constraint = bone.constraints.new('COPY_ROTATION')
            constraint.target = animated
            constraint.subtarget = bone.name
            constraint.owner_space = 'WORLD'
            constraint.target_space = 'WORLD'
    low, high = action.frame_range
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for pose in range(1, 25):
        frame = low + (high - low) * ((pose - 1) / 24)
        bpy.context.scene.frame_set(int(frame), subframe=frame - int(frame))
        _, anchor, obj = capture_pose(pose, height)
        parts.extend((anchor, obj))
    bpy.ops.object.select_all(action='DESELECT')
    for obj in parts:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = parts[1]
    output = target / filename
    bpy.ops.wm.usd_export(filepath=str(output), selected_objects_only=True, root_prim_path='/Person',
        export_materials=True, export_textures=True, relative_paths=True, export_animation=False,
        export_armatures=False, overwrite_textures=False)
    if name == 'Male_Adult_06':
        for part in reversed(parts):
            bpy.data.objects.remove(part, do_unlink=True)
        for b in rig.pose.bones:
            for c in list(b.constraints):
                b.constraints.remove(c)
            b.matrix_basis.identity()
        bpy.context.view_layer.update()
        runpy.run_path(str(Path(__file__).with_name('bake_rider.py')))['bake'](
            rig, mesh, target, target_height / height)
    return {'file': output.name, 'source': name, 'poses': 25, 'height': target_height,
            'materials': [m.name for m in mesh.data.materials],
            **({'gestures': 12} if extend else {})}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('.eden/streets/source/rocketbox'))
    parser.add_argument('--target', type=Path, default=Path('assets/visual/people'))
    parser.add_argument('--expand', action='store_true', help='Add the second cast to an existing library')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    args.target.mkdir(parents=True, exist_ok=True)
    src = args.source.resolve()
    dst = args.target.resolve()
    result = json.loads((dst/'manifest.json').read_text())['avatars'][:8] if args.expand else []
    for sex, name, filename, h in AVATARS[8 if args.expand else 0:]:
        if (src / 'Assets/Avatars/Adults' / name).is_dir():
            result.append(person(src, dst, sex, name, filename, h))
    (dst / 'manifest.json').write_text(json.dumps({'license': 'MIT', 'poses': 25, 'avatars': result}, indent=2) + '\n')
    print(json.dumps(result), flush=True)
