"""Convert a credited glTF vehicle to CityNav's compact raster mesh format."""
from pathlib import Path
import gzip
import runpy
import sys

import bpy
import numpy as np


def texture_pixels(shader):
    base = shader.inputs["Base Color"]
    if not base.links:
        return None
    node = base.links[0].from_node
    if node.type != "TEX_IMAGE" or node.image is None:
        return None
    w, h = node.image.size
    pixels = np.empty(w * h * 4, dtype=np.float32)
    node.image.pixels.foreach_get(pixels)
    return pixels.reshape(h, w, 4)


def exterior_details(result, kind):
    """Grille ribs and fictional registration plates, using the existing material slots."""
    facets = []

    def strip(x, y, w, h, depth, color, slot=17):
        side = np.sign(depth)
        corners = ((x-w*.5, y-h*.5), (x+w*.5, y-h*.5),
                   (x+w*.5, y+h*.5), (x-w*.5, y+h*.5))
        points = [(u, v, depth, *color, 0, 0, side, slot, 0, 0) for u, v in corners]
        if side < 0:
            points.reverse()
        facets.extend(((points[0], points[1], points[2]), (points[2], points[3], points[0])))

    if kind in ("suv", "hatchback"):
        suv = kind == "suv"
        for j in range(8 if suv else 6):
            h = (.54 if suv else .345) + j*.033
            for k in range(-4, 5):
                x = k*.066
                d = -2.009+.144*x*x
                strip(x,h,.066,.011,d,(.39,.4,.41),27)
                strip(x,h-.008,.066,.007,d,(.086,.09,.10))
        # Reflective trim on the leading edge of the grille.
        strip(0,.747 if suv else .478,.108,.042,-2.013,(.79,.8,.82),27)
        strip(0,.747 if suv else .478,.078,.016,-2.015,(.11,.15,.18))
    codes = {"suv": "2741", "hatchback": "2804", "family-sedan": "6270"}
    heights = {"suv": (.55,.61), "hatchback": (.41,.56), "family-sedan": (.458,.656)}
    for side, height in zip((-1,1), heights[kind]):
        base = 1.983 if kind == "family-sedan" and side == 1 else 2.018
        strip(0,height,.452,.125,side*base,(.09,.102,.11))
        strip(0,height,.428,.103,side*(base+.002),(.85,.855,.806))
        strip(-.185*side,height,.045,.102,side*(base+.004),(.08,.29,.55))
        for i, digit in enumerate(codes[kind]):
            segments = ("abcdef","bc","abdeg","abcdg","bcfg","acdfg","acdefg","abc","abcdefg","abcdfg")[int(digit)]
            for seg, (dx,dy) in zip("abcdefg",((0,2),(1,1),(1,-1),(0,-2),(-1,-1),(-1,1),(0,0))):
                if seg in segments:
                    w,h = (.009,.037) if dx else (.04,.009)
                    strip(side*((i-1.5)*.071+.016+.018*dx),height+dy*.018,w,h,side*(base+.005),(.055,.073,.077))
    result = np.concatenate([result, np.array(facets, np.float32)])
    result[:,:,2] *= 2.01 / np.max(np.abs(result[:,:,2]))
    return result


def export(source, output, kind, yaw):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    helpers = runpy.run_path(str(Path(__file__).with_name("cycles-worker.py")))
    mesh = helpers["load_actor_asset"](source, yaw)
    lower, upper = helpers["dimensions"](mesh)
    half_width, height, half_length = (1.02, 2.16, 2.33) if kind == "van" else (.92, 1.48, 2.01)
    scale = np.array([2 * half_width, 2 * half_length, height]) / (upper - lower)
    center = (upper + lower) * .5
    center[2] = lower[2]
    mesh.calc_loop_triangles()
    uv = mesh.uv_layers.active
    surface = []
    factory_lights = kind in ("hatchback", "family-sedan", "suv")
    for mat in mesh.materials:
        shader = next((node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None) if mat.use_nodes else None
        name = mat.name.casefold()
        category = (10 if any(word in name for word in ("rim", "metal", "disc", "mirror")) else
                    8 if any(word in name for word in ("glass", "window")) else
                    16 if any(word in name for word in ("paint", "coachwork")) else 0)
        if factory_lights:
            if name.startswith(("lamp_red", "light_rear", "lens_red")):
                category = 13
            elif name.startswith(("light_front", "projector", "lens")):
                category = 12
            elif name.startswith(("chrome", "rim_", "brake_disc")):
                category = 10
            elif name.startswith("trim_"):
                category = 0
        color = np.array(shader.inputs["Base Color"].default_value[:3] if shader else mat.diffuse_color[:3])
        if category == 16:
            color = np.ones(3) * .75
        elif category in (12, 13):
            color = np.array([1, .95, .78] if category == 12 else [.85, .05, .02])
        elif category == 8:
            color = np.array([.026, .040, .055])
        surface.append((category, color, texture_pixels(shader) if shader and category not in (8, 16) else None))
    output.parent.mkdir(parents=True, exist_ok=True)
    result = np.empty((len(mesh.loop_triangles), 3, 12), dtype=np.float32)
    for i, triangle in enumerate(mesh.loop_triangles):
        category, factor, texture = surface[triangle.material_index]
        for j, index in enumerate(triangle.loops):
            loop = mesh.loops[index]
            point = (np.array(mesh.vertices[loop.vertex_index].co) - center) * scale
            normal = np.array(mesh.corner_normals[index].vector) / scale
            normal /= max(np.linalg.norm(normal), 1.e-9)
            color = factor
            if uv and texture is not None:
                u, v = uv.data[index].uv
                h, w = texture.shape[:2]
                color = color * texture[int(v*h) % h, int(u*w) % w, :3]
            x, z, y = point
            nx, nz, ny = normal
            material = category if category == 16 else 17 + category
            result[i, j] = (x, y, -z, *np.sqrt(np.clip(color, 0, 1)), nx, ny, -nz, material, 0, 0)
    if factory_lights:
        result = exterior_details(result, kind)
    output.write_bytes(gzip.compress(result.astype("<f4", copy=False).tobytes(), compresslevel=8, mtime=0))
    print(kind, len(result), "triangles", output)


if __name__ == "__main__":
    source, output, kind, yaw = sys.argv[sys.argv.index("--") + 1:]
    export(Path(source).resolve(), Path(output), kind, float(yaw))
