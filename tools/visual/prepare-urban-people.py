"""Finalize baked pedestrian cutouts and validate the shared forward convention."""
import argparse
import json
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade


def prepare(root):
    for path in root.glob('*.usdc'):
        stage = Usd.Stage.Open(str(path))
        for pose in range(25):
            mesh = stage.GetPrimAtPath(f'/Person/P{pose}/PersonMesh{pose}')
            forward = UsdGeom.Xformable(mesh).GetLocalTransformation().TransformDir(Gf.Vec3d(0,-1,0))
            assert forward[1] > .999 and abs(forward[0]) < .001, (path, pose, forward)
        for prim in stage.Traverse():
            if prim.IsA(UsdShade.Shader) and '_opacity/' in str(prim.GetPath()):
                surface = UsdShade.Shader(prim)
                if surface.GetIdAttr().Get() == 'UsdPreviewSurface':
                    # Hair and lashes are cutouts, rather than transparent
                    # shells that can occlude the face in ray-traced lighting.
                    assert surface.GetInput('opacity').HasConnectedSource()
                    surface.CreateInput('opacityThreshold', Sdf.ValueTypeNames.Float).Set(.4)
        stage.GetRootLayer().Save()
    source = root/'sources.json'
    if source.is_file():
        info = json.loads(source.read_text())
        info.setdefault('conversion', {})['alphaMaskThreshold'] = .4
        source.write_text(json.dumps(info, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assets', type=Path, default=Path('assets/visual/people'))
    prepare(parser.parse_args().assets)
