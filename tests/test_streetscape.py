"""Geometry, textures and animation checks on the actual shipped street assets."""

import gzip
import json
from pathlib import Path
import unittest

import numpy as np

try:
    from pxr import Usd, UsdGeom, UsdShade
except ImportError:
    Usd = None

ROOT = Path(__file__).resolve().parents[1] / "assets/visual"


class StreetMeshes(unittest.TestCase):
    def test_factory_lights_face_the_correct_end_and_body_fits_proxy(self):
        for kind in ("hatchback", "family-sedan", "suv"):
            mesh = ROOT / "vehicles" / (kind + ".f32.gz")
            rows = np.frombuffer(
                gzip.decompress(mesh.read_bytes()), dtype="<f4"
            ).reshape(-1, 12)
            self.assertTrue(np.isfinite(rows).all())
            np.testing.assert_allclose(rows[:, :3].min(0), [-0.92, 0, -2.01], atol=0.03)
            np.testing.assert_allclose(
                rows[:, :3].max(0), [0.92, 1.48, 2.01], atol=0.03
            )
            self.assertTrue({16, 17, 25, 27, 29, 30}.issubset(set(rows[:, 9])))
            self.assertLess(rows[rows[:, 9] == 29, 2].max(), -1.5)
            self.assertGreater(rows[rows[:, 9] == 30, 2].min(), 1.2)


@unittest.skipUnless(Usd, "Use .eden/junction/usd for OpenUSD tests")
class StreetAssets(unittest.TestCase):
    def test_pose_counts_and_textures(self):
        root = ROOT / "people"
        roster = json.loads((root / "manifest.json").read_text())["avatars"]
        self.assertEqual(len({p["source"] for p in roster}), 16)
        self.assertEqual(sum(p.get("gestures", 0) for p in roster), 8 * 12)
        for record in [*roster, dict(file="commuter.usdc", poses=24)]:
            stage = Usd.Stage.Open(str(root / record["file"]))
            for pose in range(record["poses"] + record.get("gestures", 0)):
                self.assertTrue(
                    stage.GetPrimAtPath(f"/Person/P{pose}/PersonMesh{pose}")
                )
            for prim in stage.Traverse():
                if not prim.IsA(UsdShade.Shader):
                    continue
                texture = UsdShade.Shader(prim).GetInput("file")
                if texture and texture.Get():
                    self.assertTrue(
                        Path(texture.Get().resolvedPath).is_file(), str(prim.GetPath())
                    )

    def test_rider_is_grounded_and_moves(self):
        stage = Usd.Stage.Open(str(ROOT / "people/commuter.usdc"))
        bounds = UsdGeom.BBoxCache(0, ["default"])
        frames = []
        for i in range(24):
            body = stage.GetPrimAtPath(f"/Person/P{i}/PersonMesh{i}")
            self.assertTrue(stage.GetPrimAtPath(f"/Person/P{i}/Cycle{i}"))
            mesh = next(UsdGeom.Mesh(p) for p in Usd.PrimRange(body) if p.IsA(UsdGeom.Mesh))
            frames.append(np.asarray(mesh.GetPointsAttr().Get()).tobytes())
            extent = bounds.ComputeWorldBound(body.GetParent()).ComputeAlignedRange()
            self.assertLess(abs(extent.GetMin()[2]), 0.004)
            self.assertLess(max(abs(extent.GetMin()[1]), abs(extent.GetMax()[1])), 0.91)
            self.assertLess(max(abs(extent.GetMin()[0]), abs(extent.GetMax()[0])), 0.36)
        self.assertEqual(len(set(frames)), 24)

    def test_thinned_canopies_keep_full_uv_and_material_coverage(self):
        root = ROOT / "street-kit"
        manifest = json.loads((root / "manifest.json").read_text())
        for name, original in (
            ("treeStreet", "tree"),
            ("treeStreet2", "tree2"),
            ("grove", "tree2"),
        ):
            item = manifest[name]
            stage = Usd.Stage.Open(str(root / item["file"]))
            tree = next(
                UsdGeom.Mesh(p) for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)
            )
            counts = np.array(tree.GetFaceVertexCountsAttr().Get())
            self.assertEqual(item["triangles"], (counts - 2).sum())
            self.assertLess(item["triangles"], manifest[original]["triangles"] * 0.4)
            self.assertEqual(
                len(UsdGeom.PrimvarsAPI(tree).GetPrimvar("st").Get()), counts.sum()
            )
            faces = np.concatenate(
                [
                    np.asarray(s.GetIndicesAttr().Get())
                    for s in UsdGeom.Subset.GetAllGeomSubsets(tree)
                ]
            )
            np.testing.assert_array_equal(np.sort(faces), np.arange(len(counts)))
            for p in stage.Traverse():
                var = p.GetAttribute("inputs:varname")
                if var:
                    self.assertEqual(var.Get(), "st")
