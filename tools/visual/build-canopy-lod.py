"""Thin leaf cards spatially while retaining branches, UVs and cutout materials."""

import json
from pathlib import Path
import numpy as np
from pxr import Sdf, Usd, UsdGeom, Vt

ROOT = Path(__file__).resolve().parents[2] / "assets/visual"


def build(source, destination, stride):
    staging = destination.with_suffix(".tmp.usdc")
    staging.unlink(missing_ok=True)
    layer = Sdf.Layer.CreateNew(str(staging))
    layer.TransferContent(Sdf.Layer.FindOrOpen(str(source)))
    stage = Usd.Stage.Open(layer)
    mesh = next(UsdGeom.Mesh(p) for p in stage.Traverse() if p.IsA(UsdGeom.Mesh))
    subsets = UsdGeom.Subset.GetAllGeomSubsets(mesh)
    leaves = next(s for s in subsets if s.GetPrim().GetName().endswith("_leaves"))
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    old_cards = np.asarray(leaves.GetIndicesAttr().Get())
    assert np.all(counts[old_cards] == 4)
    corners = counts.cumsum()[old_cards, None] - [4, 3, 2, 1]
    points = np.asarray(mesh.GetPointsAttr().Get()).copy()
    center = points[indices[corners]].mean(axis=1)
    # A jittered sample from every small spatial group keeps the silhouette.
    spatial = np.floor(center * 10).astype(int)
    order = np.lexsort(spatial.T)
    rng = np.random.default_rng(8743)
    order = order[: len(order) // stride * stride].reshape(-1, stride)
    pick = order[np.arange(len(order)), rng.integers(stride, size=len(order))]
    keep = np.ones(len(counts), bool)
    keep[old_cards] = False
    keep[old_cards[pick]] = True
    vertices = indices[corners[pick]]
    offset = points[vertices] - center[pick, None]
    points[vertices] = center[pick, None] + offset * stride**0.44
    selected = np.repeat(keep, counts)
    used, remap = np.unique(indices[selected], return_inverse=True)
    values = points[used]
    mesh.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(values))
    mesh.GetExtentAttr().Set(
        Vt.Vec3fArray.FromNumpy(np.array([values.min(0), values.max(0)]))
    )
    mesh.GetFaceVertexCountsAttr().Set(Vt.IntArray.FromNumpy(counts[keep]))
    mesh.GetFaceVertexIndicesAttr().Set(Vt.IntArray.FromNumpy(remap.astype(np.int32)))
    assert mesh.GetNormalsInterpolation() == "faceVarying"
    mesh.GetNormalsAttr().Set(
        Vt.Vec3fArray.FromNumpy(np.asarray(mesh.GetNormalsAttr().Get())[selected])
    )
    st = UsdGeom.PrimvarsAPI(mesh).GetPrimvar("st")
    assert st.GetInterpolation() == "faceVarying" and not st.IsIndexed()
    st.Set(Vt.Vec2fArray.FromNumpy(np.asarray(st.Get())[selected]))
    mapping = keep.cumsum() - 1
    for sub in subsets:
        rows = np.asarray(sub.GetIndicesAttr().Get())
        sub.GetIndicesAttr().Set(
            Vt.IntArray.FromNumpy(mapping[rows[keep[rows]]].astype(np.int32))
        )
    # Blender's branch shaders still requested UVMap after the original
    # canopy export renamed the only texture coordinate set to st.
    for prim in stage.Traverse():
        var = prim.GetAttribute("inputs:varname")
        if var and var.Get() == "UVMap":
            var.Set("st")
    layer.Save()
    staging.replace(destination)
    return dict(leafCards=len(pick), triangles=int((counts[keep] - 2).sum()))


if __name__ == "__main__":
    path = ROOT / "street-kit/manifest.json"
    data = json.loads(path.read_text())
    for key, name, stride in (
        ("tree", "treeStreet", 3),
        ("tree2", "treeStreet2", 3),
        ("tree2", "grove", 14),
    ):
        base = data[key]
        source = (path.parent / base["file"]).resolve()
        out = source.with_name(name + ".usdc")
        info = build(source, out, stride)
        data[name] = dict(
            base, **info, file=str(Path(base["file"]).with_name(out.name))
        )
        print(name, info)
    path.write_text(json.dumps(data, indent=2) + "\n")
