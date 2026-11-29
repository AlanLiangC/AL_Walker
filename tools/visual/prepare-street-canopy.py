"""Preserve the street tree's leaf coverage with bounded, textured leaf cards.

Run with the project's USD/Python environment. The original tree.usdc remains
the source for the simplified trunk and branches; the original glTF supplies
leaf positions, UVs and connectivity. No textures are generated or modified.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from pxr import Sdf, Usd, UsdGeom, UsdShade, Vt


def canopy(source, original, output):
    gltf = json.loads(source.read_text())
    buffers = [(source.parent / item["uri"]).read_bytes() for item in gltf["buffers"]]

    def accessor(index):
        item = gltf["accessors"][index]
        view = gltf["bufferViews"][item["bufferView"]]
        dtype = np.dtype({5126: "<f4", 5125: "<u4", 5123: "<u2"}[item["componentType"]])
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[item["type"]]
        return np.ndarray((item["count"], width), dtype, buffers[view["buffer"]],
                          view.get("byteOffset", 0) + item.get("byteOffset", 0),
                          strides=(view.get("byteStride", width * dtype.itemsize), dtype.itemsize))

    parts = gltf["meshes"][0]["primitives"]
    leaf = next(part for part in parts if gltf["materials"][part["material"]]["name"].endswith("_leaves"))
    points = accessor(leaf["attributes"]["POSITION"])
    uv = accessor(leaf["attributes"]["TEXCOORD_0"])
    triangles = accessor(leaf["indices"]).reshape(-1, 3)
    edges = coo_matrix((np.ones(triangles.size, np.uint8),
                        (triangles.ravel(), triangles[:, [1, 2, 0]].ravel())),
                       shape=(len(points), len(points))).tocsr()
    count, labels = connected_components(edges, directed=False)
    order = np.argsort(labels, kind="stable")
    groups = np.split(order, np.cumsum(np.bincount(labels))[:-1])
    all_points = np.concatenate([accessor(part["attributes"]["POSITION"]) for part in parts])
    # glTF Y-up -> the existing normalized Z-up USD asset coordinates.
    all_points = all_points[:, [0, 2, 1]] * [1, -1, 1]
    low, high = all_points.min(0), all_points.max(0)
    vertices, coords = [], []
    for group in groups:
        local_uv = uv[group].astype(np.float64)
        lo, hi = local_uv.min(0), local_uv.max(0)
        if min(hi - lo) < 1e-6:
            continue
        # Fit each connected leaf cluster separately. Global edge collapse
        # erases entire leaves once its triangle budget is below their count.
        fit, _, rank, _ = np.linalg.lstsq(np.c_[local_uv, np.ones(len(group))], points[group], rcond=None)
        if rank < 3:
            continue
        corners = np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]])
        card = np.c_[corners, np.ones(4)] @ fit
        card = (card[:, [0, 2, 1]] * [1, -1, 1] - low) / (high - low)
        if np.linalg.norm(np.cross(card[1] - card[0], card[3] - card[0])) < 1e-10:
            continue
        vertices.append(card)
        coords.append(corners * [1, -1] + [0, 1])  # glTF and USD texture origins differ.
    vertices, coords = np.asarray(vertices, np.float32), np.asarray(coords, np.float32)
    output.parent.mkdir(parents=True, exist_ok=True)
    layer = Sdf.Layer.CreateNew(str(output))
    layer.TransferContent(Sdf.Layer.FindOrOpen(str(original)))
    stage = Usd.Stage.Open(layer)
    mesh = next(UsdGeom.Mesh(prim) for prim in stage.Traverse() if prim.IsA(UsdGeom.Mesh))
    subsets = UsdGeom.Subset.GetAllGeomSubsets(mesh)
    leaves = next(subset for subset in subsets if subset.GetPrim().GetName().endswith("_leaves"))
    old_points = np.asarray(mesh.GetPointsAttr().Get(), np.float32)
    old_counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get(), np.int32)
    old_indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), np.int32)
    keep = np.ones(len(old_counts), bool)
    keep[np.asarray(leaves.GetIndicesAttr().Get())] = False
    corners = np.repeat(keep, old_counts)
    old_faces = np.full(len(keep), -1, np.int32)
    old_faces[keep] = np.arange(keep.sum())
    for primvar in UsdGeom.PrimvarsAPI(mesh).GetPrimvarsWithValues():
        if primvar.GetTypeName() != Sdf.ValueTypeNames.TexCoord2fArray:
            continue
        values = np.asarray(primvar.ComputeFlattened(), np.float32)
        if primvar.GetInterpolation() == "vertex":
            values = values[old_indices]
        assert len(values) == len(corners), primvar.GetPrimvarName()
        primvar.BlockIndices()
        primvar.SetInterpolation("faceVarying")
        primvar.Set(Vt.Vec2fArray.FromNumpy(np.concatenate([values[corners], coords.reshape(-1, 2)])))
    normals = np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 3] - vertices[:, 0])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    old_normals = np.asarray(mesh.GetNormalsAttr().Get(), np.float32)
    assert mesh.GetNormalsInterpolation() == "faceVarying"
    mesh.GetNormalsAttr().Set(Vt.Vec3fArray.FromNumpy(np.concatenate([old_normals[corners], np.repeat(normals, 4, axis=0)])))
    used, remapped = np.unique(old_indices[corners], return_inverse=True)
    combined = np.concatenate([old_points[used], vertices.reshape(-1, 3)])
    mesh.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(combined))
    mesh.GetExtentAttr().Set(Vt.Vec3fArray.FromNumpy(np.array([combined.min(0), combined.max(0)], np.float32)))
    mesh.GetFaceVertexCountsAttr().Set(Vt.IntArray.FromNumpy(np.r_[old_counts[keep], np.full(len(vertices), 4, np.int32)]))
    mesh.GetFaceVertexIndicesAttr().Set(Vt.IntArray.FromNumpy(np.r_[remapped.astype(np.int32),
        np.arange(vertices.size // 3, dtype=np.int32) + len(used)]))
    mesh.CreateDoubleSidedAttr(True)
    for subset in subsets:
        indices = np.asarray(subset.GetIndicesAttr().Get(), np.int32)
        subset.GetIndicesAttr().Set(Vt.IntArray.FromNumpy(
            np.arange(len(vertices), dtype=np.int32) + int(keep.sum()) if subset == leaves else old_faces[indices]))
    material, _ = UsdShade.MaterialBindingAPI(leaves.GetPrim()).ComputeBoundMaterial()
    surface = next(UsdShade.Shader(prim) for prim in material.GetPrim().GetChildren()
                   if prim.IsA(UsdShade.Shader) and UsdShade.Shader(prim).GetIdAttr().Get() == "UsdPreviewSurface")
    color = surface.GetInput("diffuseColor").GetConnectedSource()
    texture = UsdShade.Shader(color[0].GetPrim())
    surface.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(texture.CreateOutput("r", Sdf.ValueTypeNames.Float))
    surface.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(.035)
    surface.GetInput("metallic").DisconnectSource()
    surface.GetInput("metallic").Set(0)
    surface.GetInput("roughness").DisconnectSource()
    surface.GetInput("roughness").Set(.75)
    layer.Save()
    triangles = int(sum(old_counts[keep] - 2) + len(vertices) * 2)
    manifest_path = output.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["tree"].update(file=output.name, triangles=triangles, leafCards=len(vertices))
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({"components": count, "leafCards": len(vertices), "triangles": triangles,
                      "output": str(output), "bytes": output.stat().st_size}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(".eden/streets/source/polyhaven/tree_small_02/tree_small_02_1k.gltf"))
    parser.add_argument("--original", type=Path, default=Path("assets/visual/street-kit/tree.usdc"))
    parser.add_argument("--output", type=Path, default=Path("assets/visual/street-kit/tree-canopy.usdc"))
    args = parser.parse_args()
    canopy(args.source.resolve(), args.original.resolve(), args.output.resolve())
