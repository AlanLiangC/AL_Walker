"""Finalize baked pedestrian cutouts and validate the shared forward convention."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade


def clean_hair_fringes(textures_dir):
    for path in sorted(textures_dir.glob('*opacity*.png')):
        im = Image.open(path).convert('RGBA')
        arr = np.asarray(im, dtype=np.uint8).copy()
        alpha = arr[..., 3]
        opaque = alpha > 160
        if not opaque.any():
            continue
        mean_rgb = arr[opaque, :3].mean(axis=0).astype(np.uint8)
        arr[alpha < 64, :3] = mean_rgb
        fringe = (alpha >= 64) & (alpha < 180)
        if fringe.any():
            w = ((alpha[fringe].astype(np.float32) - 64.0) / 116.0)[:, None]
            arr[fringe, :3] = (arr[fringe, :3] * w + mean_rgb[None, :] * (1.0 - w)).astype(np.uint8)
        Image.fromarray(arr, 'RGBA').save(path)


def prepare(root):
    if (root / 'textures').is_dir():
        clean_hair_fringes(root / 'textures')
    for path in root.glob('*.usdc'):
        stage = Usd.Stage.Open(str(path))
        rider = path.name == 'commuter.usdc'
        poses = [p for p in stage.GetPrimAtPath('/Person').GetChildren()
                 if p.GetName().startswith('P') and p.GetName()[1:].isdigit()]
        assert len(poses) in ((24,) if rider else (25, 37)), (path, len(poses))
        for pose in range(len(poses)):
            mesh = stage.GetPrimAtPath(f'/Person/P{pose}/PersonMesh{pose}')
            if rider:
                assert mesh and stage.GetPrimAtPath(f'/Person/P{pose}/Cycle{pose}')
                continue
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
