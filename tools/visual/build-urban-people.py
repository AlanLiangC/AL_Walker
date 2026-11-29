"""Bake MIT Rocketbox walk cycles to 24 deterministic shared USD poses.

Run in Blender. Traffic still supplies identity, position, heading and progress;
there are no independently ticking animation actors in the simulation.
"""
import argparse
import json
import math
from pathlib import Path
import sys
import bpy
from mathutils import Vector


def person(source, target, sex):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    name = 'Male_Adult_01' if sex == 'm' else 'Female_Adult_01'
    folder = source / 'Assets/Avatars/Adults' / name
    bpy.ops.import_scene.fbx(filepath=str(folder / 'Export' / (name+'.fbx')))
    rig = next(o for o in bpy.context.scene.objects if o.type == 'ARMATURE')
    mesh = next(o for o in bpy.context.scene.objects if o.type == 'MESH')
    rig.name = 'AvatarRig'
    for mat in mesh.data.materials:
        nodes = mat.node_tree.nodes
        surface = nodes.get('Principled BSDF')
        for node in list(nodes):
            if node.type not in ('BSDF_PRINCIPLED','OUTPUT_MATERIAL'): nodes.remove(node)
        surface.inputs['Metallic'].default_value = 0
        surface.inputs['Roughness'].default_value = .65
        prefix, part = mat.name.split('_',1)
        color_path = folder / 'Textures' / (prefix+'_'+part+'_color.tga')
        if color_path.is_file():
            image = bpy.data.images.load(str(color_path),check_existing=False)
            image.pack()
            (target/'textures').mkdir(exist_ok=True)
            image.filepath_raw=str(target/'textures'/color_path.with_suffix('.png').name)
            image.file_format='PNG';image.save()
            texture = nodes.new('ShaderNodeTexImage');texture.image=image
            mat.node_tree.links.new(texture.outputs['Color'],surface.inputs['Base Color'])
            if part == 'opacity':
                mat.node_tree.links.new(texture.outputs['Alpha'],surface.inputs['Alpha'])
                mat.surface_render_method='DITHERED'
        normal_path = folder / 'Textures' / (prefix+'_'+part+'_normal.tga')
        if normal_path.is_file():
            normal = nodes.new('ShaderNodeTexImage');normal.image=bpy.data.images.load(str(normal_path),check_existing=False)
            normal.image.colorspace_settings.name='Non-Color'
            normal.image.pack()
            normal.image.filepath_raw=str(target/'textures'/normal_path.with_suffix('.png').name)
            normal.image.file_format='PNG';normal.image.save()
            mapping = nodes.new('ShaderNodeNormalMap');mapping.inputs['Strength'].default_value=.6
            mat.node_tree.links.new(normal.outputs['Color'],mapping.inputs['Color'])
            mat.node_tree.links.new(mapping.outputs['Normal'],surface.inputs['Normal'])
    bpy.ops.import_scene.fbx(filepath=str(source / 'Assets/Animations/all_animations_max_motextr_xy' /
                                         (sex+'_walk_neutral.max.fbx')))
    animated = next(o for o in bpy.context.scene.objects if o.type=='ARMATURE' and o!=rig and o.animation_data and o.animation_data.action)
    action = animated.animation_data.action
    # The two FBX generations use different local bind axes. Copy evaluated
    # world rotations, keeping the target avatar's joint lengths and root.
    rig.animation_data_clear()
    for bone in rig.pose.bones:
        if bone.name in animated.pose.bones:
            constraint=bone.constraints.new('COPY_ROTATION')
            constraint.target=animated;constraint.subtarget=bone.name
            constraint.owner_space='WORLD';constraint.target_space='WORLD'
    low, high = action.frame_range
    depsgraph=bpy.context.evaluated_depsgraph_get()
    parts=[]
    height=None
    ground=None
    for pose in range(25):
        frame=low+(high-low)*(max(0,pose-1)/24)
        bpy.context.scene.frame_set(int(frame),subframe=frame-int(frame))
        evaluated=mesh.evaluated_get(depsgraph)
        data=bpy.data.meshes.new_from_object(evaluated,preserve_all_data_layers=True,depsgraph=depsgraph)
        pelvis=rig.matrix_world @ rig.pose.bones['Bip01 Pelvis'].matrix.translation
        world=[mesh.matrix_world @ v.co for v in data.vertices]
        data.transform(mesh.matrix_world)
        ground=min(v.z for v in world)
        if height is None:
            height=max(v.z for v in world)-ground
        for v,p in zip(data.vertices,world):
            v.co=Vector(((p.x-pelvis.x)/height*1.76,(p.y-pelvis.y)/height*1.76,(p.z-ground)/height*1.76))
        data.update()
        anchor=bpy.data.objects.new('P'+str(pose),None);bpy.context.collection.objects.link(anchor)
        obj=bpy.data.objects.new('PersonMesh'+str(pose),data);bpy.context.collection.objects.link(obj);obj.parent=anchor
        # Canonical forward is USD +Y (CityNav yaw=0 -> world -Z). Keep this
        # below the pose anchor, which the live RTX worker moves to hide poses.
        obj.rotation_euler.z=math.pi
        parts.extend((anchor,obj))
    # A neutral idle made from opposing phases avoids a frozen T-pose.
    a,b=parts[3].data,parts[27].data
    idle=parts[1].data
    for v,p,q in zip(idle.vertices,a.vertices,b.vertices): v.co=(p.co+q.co)*.5
    idle.update()
    bpy.ops.object.select_all(action='DESELECT')
    for obj in parts: obj.select_set(True)
    bpy.context.view_layer.objects.active=parts[1]
    output=target / (sex+'-walker.usdc')
    bpy.ops.wm.usd_export(filepath=str(output),selected_objects_only=True,root_prim_path='/Person',
        export_materials=True,export_textures=True,relative_paths=True,export_animation=False,
        export_armatures=False,overwrite_textures=False)
    return {'file':output.name,'source':name,'poses':25,'height':1.76,
            'materials':[m.name for m in mesh.data.materials]}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=Path('.eden/streets/source/rocketbox'))
    parser.add_argument('--target',type=Path,default=Path('assets/visual/people'))
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    args.target.mkdir(parents=True,exist_ok=True)
    result=[person(args.source.resolve(),args.target.resolve(),s) for s in ('m','f')]
    (args.target/'manifest.json').write_text(json.dumps({'license':'MIT','poses':25,'avatars':result},indent=2)+'\n')
    print(json.dumps(result),flush=True)
