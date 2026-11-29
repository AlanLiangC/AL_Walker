"""Prepare the simplified branch source for prepare-street-canopy.py in Blender."""
import argparse
from importlib.machinery import SourceFileLoader
import json
from pathlib import Path
import sys

import bpy


def build(source, target):
    street = SourceFileLoader('street_build', str(Path(__file__).with_name('build-street-kit.py'))).load_module()
    obj, = street.load(source, 'island_tree_01').values()
    street.choose([obj])
    obj.data.calc_loop_triangles()
    modifier = obj.modifiers.new('Branch LOD', 'DECIMATE')
    modifier.ratio = min(1, 35000/len(obj.data.loop_triangles))
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    for mat in obj.data.materials:
        alpha = mat.node_tree.nodes.get('Principled BSDF').inputs['Alpha']
        for link in list(alpha.links):
            mat.node_tree.links.remove(link)
        alpha.default_value = 1
    target.mkdir(parents=True, exist_ok=True)
    info = street.export(target/'tree-base.usdc', [obj])
    (target/'manifest.json').write_text(json.dumps({'tree':info | {'file':'tree-base.usdc'}}, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('.eden/streets/source/urban'))
    parser.add_argument('--target', type=Path, default=Path('assets/visual/urban-kit'))
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    build(args.source.resolve(), args.target.resolve())
