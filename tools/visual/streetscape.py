"""Street-scale details for the synthetic layouts, in metres and USD Z-up.

No new obstacle sites are sampled in the walkable area. Tall objects use the
existing tree/prop anchors, interiors stay behind their facade, and the remote
skyline, groves and harbour stay outside the navigation footprint.
"""

from collections import defaultdict
from functools import lru_cache
from math import cos, floor, sin, sqrt, tau
from random import Random

import numpy as np
from pxr import UsdGeom, UsdShade, Vt


@lru_cache(None)
def linear(rgb):
    return tuple(((v / 255 + 0.055) / 1.055) ** 2.4 for v in bytes.fromhex(rgb))


class Details:
    """Vertex-painted geometry in spatial batches. No mesh component per leaf."""

    def __init__(self):
        self.groups = defaultdict(lambda: ([], [], [], []))

    def face(self, points, color, finish="matte", root=None):
        x, y, z = points[0]
        group = (floor(x / 32) + 100, floor(y / 32) + 100, finish)
        vertices, counts, colors, normals = self.groups[group]
        (_, (a, b, c), (d, e, f), *_) = points
        a, b, c, d, e, f = a - x, b - y, c - z, d - x, e - y, f - z
        u, v, w = b * f - c * e, c * d - a * f, a * e - b * d
        length = sqrt(u * u + v * v + w * w)
        if length < 1e-9:
            return
        n = len(points)
        vertices.extend(points)
        counts.append(n)
        if finish == "garden":
            # A leaf cluster is lit as a rounded canopy, even with crossed cards.
            normals.extend([(u / length * 0.32, v / length * 0.32, 0.95)] * n)
        else:
            normals.extend([(u / length, v / length, w / length)] * n)
        if root:
            colors.extend([linear(root)] * 2 + [linear(color)] * (n - 2))
        else:
            colors.extend([linear(color)] * n)

    def tube(self, a, b, r, color, tip=None, steps=6, finish="matte"):
        x, y, z = a
        u, v, w = b[0] - x, b[1] - y, b[2] - z
        length = sqrt(u * u + v * v + w * w)
        if length < 0.0001:
            return
        horizontal = sqrt(u * u + v * v)
        i, j = (v / horizontal, -u / horizontal) if horizontal > 1e-6 else (1, 0)
        p, q, h = -j * w / length, i * w / length, (u * j - v * i) / length
        if tip is None:
            tip = r
        prev = last = None
        for k in range(steps + 1):
            c, s = cos(k * tau / steps), sin(k * tau / steps)
            dx, dy, dz = i * c + p * s, j * c + q * s, h * s
            lo = (x + r * dx, y + r * dy, z + r * dz)
            hi = (b[0] + tip * dx, b[1] + tip * dy, b[2] + tip * dz)
            if k:
                self.face((prev, lo, hi, last), color, finish)
            prev, last = lo, hi

    def box(self, x, y, z, w, d, h, color, finish="matte"):
        x0, x1, y0, y1 = x - w / 2, x + w / 2, y - d / 2, y + d / 2
        corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        lower = [(a, b, z) for a, b in corners]
        upper = [(a, b, z + h) for a, b in corners]
        self.face(upper, color, finish)
        for i in range(4):
            self.face((lower[i - 1], lower[i], upper[i], upper[i - 1]), color, finish)

    def save(self, stage):
        paths = {
            "matte": "/Materials/Surface_0",
            "metal": "/Materials/Surface_10",
            "glow": "/UrbanMaterials/ShopCove",
            "amber": "/UrbanMaterials/Lantern",
            "garden": "/UrbanMaterials/Planting",
        }
        triangles = 0
        for (x, y, kind), (pts, counts, colors, normals) in self.groups.items():
            m = UsdGeom.Mesh.Define(stage, f"/World/StreetDetail/B{x}_{y}_{kind}")
            m.CreateSubdivisionSchemeAttr("none")
            m.CreateDoubleSidedAttr(True)
            for attr, values in (
                (m.CreatePointsAttr(), pts),
                (m.CreateNormalsAttr(), normals),
                (m.CreateDisplayColorPrimvar("vertex"), colors),
            ):
                attr.Set(Vt.Vec3fArray.FromNumpy(np.asarray(values, np.float32)))
            m.SetNormalsInterpolation("vertex")
            m.CreateFaceVertexCountsAttr(
                Vt.IntArray.FromNumpy(np.asarray(counts, np.int32))
            )
            m.CreateFaceVertexIndicesAttr(
                Vt.IntArray.FromNumpy(np.arange(len(pts), dtype=np.int32))
            )
            UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(
                UsdShade.Material.Get(stage, paths[kind])
            )
            triangles += len(pts) - 2 * len(counts)
        return dict(triangles=triangles, batches=len(self.groups))


WOOD = ("67442d", "875632", "a5794a", "492f24")
GOODS = (
    "c19155",
    "deb477",
    "7b392a",
    "b96839",
    "958353",
    "345545",
    "316074",
    "dfccb1",
    "7b886b",
)
GREEN = ("344f26", "576b32", "78813e", "394d2d", "3b6538", "6a8043", "858349")
FLOWERS = ("f4c75c", "eb7858", "f2e4ad", "b66893")


def bouquet(out, rng, x, y, z, radius, height, count=28, flowers=False):
    """Bent leaf blades fan out from a darker interior."""
    for j in range(count):
        a = j * 2.39996
        u, v = cos(a), sin(a)
        d = radius * rng.uniform(0.42, 1.08)
        w = radius * rng.uniform(0.055, 0.17)
        h = height * rng.uniform(0.45, 1.18)

        def at(t, dz, side=0):
            return (x + u * d * t - v * side, y + v * d * t + u * side, z + h * dz)

        color = rng.choice(GREEN)
        out.face(
            (
                at(0.08, 0, -w * 0.24),
                at(0.08, 0, w * 0.24),
                at(0.66, 0.87, w),
                at(0.66, 0.87, -w),
            ),
            color,
            "garden",
            "182b16",
        )
        out.face(
            (at(0.66, 0.87, -w), at(0.66, 0.87, w), at(1, rng.uniform(0.52, 1.17))),
            color,
            "garden",
        )
        if flowers and j % 5 == 0:
            t = at(0.66, 0.9)
            out.box(*t, 0.045, 0.046, 0.036, rng.choice(FLOWERS))


def palm(out, rng, x, y, height):
    """Banded, slightly leaning trunk with curved, pinnate fronds."""
    dx, dy = rng.uniform(-0.37, 0.37), rng.uniform(-0.37, 0.37)
    h = height * 0.83
    base = (x, y, -0.075)
    for i in range(19):
        t = (i + 1) / 19
        top = (x + dx * t * t, y + dy * t * t, h * t)
        r = 0.137 + 0.064 * (1 - t) ** 5 + 0.022 * t**8
        out.tube(base, top, r, rng.choice(("765439", "69492e", "80634b")), r + 0.012, 8)
        base = top
    x, y, _ = top
    for i in range(19):
        a = i * 2.39996 + rng.uniform(-0.13, 0.13)
        u, v = cos(a), sin(a)
        rise = rng.uniform(1.25, 1.78)
        length = height * rng.uniform(0.29, 0.4)
        bend = 0.62 + (i / 18) ** 1.4 * 2.95

        def spine(t):
            return (
                x + length * u * t,
                y + length * v * t,
                h + rise * t * 1.7 - bend * t * t,
            )

        for j in range(5):
            out.tube(
                spine(j / 5),
                spine((j + 1) / 5),
                0.034 - 0.005 * j,
                "737139",
                0.029 - 0.005 * j,
                3,
                "garden",
            )
        for j in range(15):
            t = 0.12 + j * 0.055
            w = 0.17 + 0.36 * sin(t * 3.2)
            start, end = spine(t), spine(t + 0.046)
            for s in (-1, 1):
                k = w * rng.uniform(0.65, 1.06)
                leaf = spine(t + 0.13)
                tip = (leaf[0] - v * s * k, leaf[1] + u * s * k, leaf[2] - 0.62 * k)
                out.face((start, end, tip), rng.choice(GREEN), "garden", "284022")


def meadow(out, rng, land):
    """Low clumps confined to actual lawn. Exclude walks, kerbs and hardscape."""
    clear = defaultdict(list)

    def exclude(x1, z1, x2, z2, margin=0):
        x1, x2 = min(x1, x2) - margin, max(x1, x2) + margin
        z1, z2 = min(z1, z2) - margin, max(z1, z2) + margin
        for i in range(floor(x1 / 4), floor(x2 / 4) + 1):
            for j in range(floor(z1 / 4), floor(z2 / 4) + 1):
                clear[i, j].append((x1, z1, x2, z2))

    for name, margin in [
        ("water", 0.3),
        ("roads", 1.7),
        ("buildings", 0.52),
        ("plazas", 0.15),
        ("zones", 0.1),
        ("props", 0.2),
        ("cycleLanes", 1.7),
        ("barriers", 0.1),
    ]:
        for box in land.get(name, ()):
            exclude(*(box[k] for k in ("x1", "z1", "x2", "z2")), margin)
    for node in land["nodes"]:
        exclude(node["x"], node["z"], node["x"], node["z"], 2.56)
    for edge in land["edges"]:
        a, b = land["nodes"][edge["from"]], land["nodes"][edge["to"]]
        exclude(a["x"], a["z"], b["x"], b["z"], 1.91)
    b = land["bounds"]
    for _ in range(1950):
        px, pz = rng.uniform(b["x1"], b["x2"]), rng.uniform(b["z1"], b["z2"])
        for _ in range(11):
            x, z = px + rng.gauss(0, 0.41), pz + rng.gauss(0, 0.38)
            if any(
                a < x < c and d < z < e
                for a, d, c, e in clear.get((floor(x / 4), floor(z / 4)), ())
            ):
                continue
            h = rng.uniform(0.044, 0.105)
            for j in range(4):
                angle = j * 2.4 + x
                u, v = cos(angle) * 0.009, sin(angle) * 0.009
                out.face(
                    (
                        (x - u, -z - v, -0.049),
                        (x + u, -z + v, -0.049),
                        (x + v * 9, -z - u * 9, h * rng.random() + 0.01),
                    ),
                    rng.choice(("91a048", "c4bb75", "93a155", "9b994f")),
                    "garden",
                    "676637",
                )


def harbour(out, rng, land):
    """Moorings inside the water lots and a breakwater beyond the south edge."""
    y = -land["bounds"]["z2"] - 46
    for side in (-1, 1):
        x = side * 29
        out.box(x + side * 37, y, -0.3, 74, 3.2, 1.23, "766654")
        out.box(x + side * 37, y, 0.93, 74, 3.3, 0.16, "c7b69b")
        shade = "bb331e" if side < 0 else "2f6a55"
        for j in range(7):
            z = 1.09 + j * 0.79
            out.tube(
                (x, y, z),
                (x, y, z + 0.79),
                1.04 - 0.06 * j,
                shade if j % 2 == 0 else "f2ecdd",
                0.98 - 0.06 * j,
                steps=12,
            )
        out.box(x, y, 6.61, 1.68, 1.68, 0.19, "27333e")
        out.box(x, y, 6.8, 0.79, 0.79, 0.84, "ffd482", "glow")
        out.tube((x, y, 7.64), (x, y, 8.26), 0.92, shade, 0.04, steps=12)
        for j in range(3):
            a, b = x * 0.68, y + 8 + 9 * j
            out.tube((a, b, -0.12), (a, b, 0.48), 0.39, shade, 0.24, steps=8)
            out.tube((a, b, 0.48), (a, b, 1.24), 0.104, "faf0d5", 0.075)
            out.tube((a, b, 1.24), (a, b, 1.57), 0.16, shade, 0.035)
    for basin in land["water"]:
        x1, x2, y1, y2 = basin["x1"], basin["x2"], -basin["z2"], -basin["z1"]
        long_x = x2 - x1 > y2 - y1
        span, depth = sorted((x2 - x1, y2 - y1), reverse=True)
        if span < 6 or depth < 3:
            continue
        count = min(11, int(span / 6.5))
        for i in range(count):
            x, y = (x1 + x2) / 2, (y1 + y2) / 2
            delta = (i + 0.5 - count / 2) * span / count
            x += delta if long_x else 0
            y += 0 if long_x else delta
            u, v = (1, 0) if long_x else (0, 1)

            def at(a, b, h):
                return (x + u * a - v * b, y + v * a + u * b, h)

            hull = (
                (-2, -0.62),
                (0.52, -0.73),
                (1.58, -0.42),
                (2.34, 0),
                (1.58, 0.42),
                (0.52, 0.73),
                (-2, 0.62),
            )
            paint = rng.choice(("f8f2da", "a64b31", "193d59", "e7dfc2"))
            for j, (a, b) in enumerate(hull):
                c, d = hull[j - 1]
                out.face(
                    (
                        at(c * 0.85, d * 0.72, -0.15),
                        at(a * 0.85, b * 0.72, -0.15),
                        at(a, b, 0.48),
                        at(c, d, 0.48),
                    ),
                    paint,
                )
                out.face(
                    (at(c, d, 0.48), at(a, b, 0.48), at(a, b, 0.56), at(c, d, 0.56)),
                    "ede5d4",
                )
                out.face((at(c, d, 0.56), at(a, b, 0.56), at(0, 0, 0.56)), "aa764e")
            out.box(*at(0.04, 0, 0.55), 1.26, 0.99, 0.34, "eee2c7")
            out.box(*at(0.02, 0, 0.71), 1.28, 1, 0.12, "1a3845")
            tip = at(0.28, 0, rng.uniform(5, 7.3))
            out.tube(at(0.28, 0, 0.89), tip, 0.039, "eee9d4", 0.018)
            out.tube(at(0.28, 0, 1.31), at(-1.85, 0, 1.31), 0.085, "224560")
            for a in (-1.95, 2.22):
                out.tube(at(a, 0, 0.55), tip, 0.008, "61534e", steps=3)
            for a in (-2.46, 2.46):
                out.tube(at(a, 1.18, -0.2), at(a, 1.18, 0.73), 0.098, "705543")
                out.tube(at(a, 1.18, 0.72), at(a, 1.18, 0.81), 0.11, "cdbda2")
            out.face(
                (
                    tip,
                    (tip[0], tip[1], tip[2] - 0.4),
                    (tip[0] + 0.76, tip[1] + 0.25, tip[2] - 0.3),
                ),
                "c14731",
            )


def furniture(out, rng, land, family):
    for p in land["props"]:
        kind = p["kind"]
        x, y = (p["x1"] + p["x2"]) / 2, -(p["z1"] + p["z2"]) / 2
        if kind == "planter":
            for _ in range(3):
                bouquet(
                    out,
                    rng,
                    x + rng.uniform(-0.18, 0.18),
                    y + rng.uniform(-0.18, 0.18),
                    0.44,
                    0.32,
                    0.55,
                    16,
                    True,
                )
        elif kind == "cafe_table":
            for angle in (1.0, 4.0):
                a, b = x + 0.21 * cos(angle), y + 0.21 * sin(angle)
                out.tube((a, b, 0.765), (a, b, 0.87), 0.039, "eee8dc", 0.046, 8)
                out.tube((a, b, 0.86), (a, b, 0.862), 0.036, "53321c", 0.001, 8)
            out.tube(
                (x + 0.12, y, 0.76), (x + 0.12, y, 0.91), 0.063, "884b34", 0.074, 8
            )
            bouquet(out, rng, x + 0.12, y, 0.9, 0.114, 0.13, 12, True)
        elif kind in ("kiosk", "stall", "shelter"):
            long_x = p["x2"] - p["x1"] > p["z2"] - p["z1"]
            w = 1.0 if kind != "shelter" else 1.27
            for i in range(6):
                f = (i - 2.5) * w * 0.34
                a, b = (x + f, y + 0.67) if long_x else (x + 0.67, y + f)
                top = 2.52 if kind != "kiosk" else 2.65
                out.tube(
                    (a, b, top - 0.21), (a, b, top + 0.02), 0.009, "44362c", steps=4
                )
                out.tube(
                    (a, b, top - 0.34),
                    (a, b, top - 0.21),
                    0.042,
                    "ffdf8f",
                    0.069,
                    6,
                    "glow",
                )
        elif kind == "utility_box":
            w, d = max(p["x2"] - p["x1"], 0.54), max(p["z2"] - p["z1"], 0.54)
            h = p.get("height", 1.38)
            for s in (-1, 1):
                for j in range(6):
                    out.box(
                        x + s * w * 0.505,
                        y,
                        h - 0.20 - 0.043 * j,
                        0.025,
                        d * 0.57,
                        0.017,
                        "34454b",
                    )
                out.box(x, y + s * d * 0.505, h * 0.75, w * 0.54, 0.021, 0.09, "c49241")
                out.box(x, y + s * d * 0.51, h * 0.74, w * 0.27, 0.021, 0.055, "28353a")
    for i, (x, z, *_) in enumerate(land["lamps"]):
        # Hanging baskets and street pennants sit above pedestrian headroom.
        y = -z
        if i % 3 == 0 and family not in ("works", "depot"):
            out.tube((x, y, 3.14), (x + 0.48, y, 3.14), 0.029, "263033")
            for dx in (0.31, 0.58):
                out.tube(
                    (x + 0.44, y, 3.14), (x + dx, y, 2.85), 0.008, "323937", steps=3
                )
            out.tube(
                (x + 0.44, y, 2.65), (x + 0.44, y, 2.84), 0.102, "9b543c", 0.208, 9
            )
            bouquet(out, rng, x + 0.44, y, 2.82, 0.32, 0.23, 36, True)
        elif i % 3 == 1:
            color = rng.choice(("a34529", "14635c", "183c51", "bc7b32"))
            out.tube((x, y, 3.82), (x - 0.74, y, 3.82), 0.023, "3b4549")
            for j in range(12):
                s, t = j / 12, (j + 1) / 12

                def flag(u, v):
                    return (
                        x - 0.09 - 0.63 * u,
                        y + 0.05 * sin(7 * u + v),
                        3.82 - v - 0.07 * sin(3.14 * u),
                    )

                bands = (0, 0.13, 0.174, 0.88, 0.924, 1.08)
                for n, (v, V) in enumerate(zip(bands, bands[1:])):
                    out.face(
                        (flag(s, v), flag(t, v), flag(t, V), flag(s, V)),
                        color if n % 2 == 0 else "e8cf9f",
                    )
    if family in ("market", "nightmarket", "plaza", "oldtown"):
        # The strings terminate on the two existing lamp shafts. Never span a
        # diagonal through a parcel, or stretch across a missing pole.
        for i, (x, z, *_) in enumerate(land["lamps"]):
            for X, Z, *_ in land["lamps"][i + 1 :]:
                span = sqrt((X - x) ** 2 + (Z - z) ** 2)
                if min(abs(X - x), abs(Z - z)) > 0.01 or not 4 < span < 33:
                    continue
                count = round(span / 1.48)
                old = None
                for j in range(count + 1):
                    t = j / count
                    a, b = x + t * (X - x), -z - t * (Z - z)
                    h = 4.37 - 0.65 * sin(t * tau / 2)
                    tip = (a, b, h)
                    if j:
                        out.tube(old, tip, 0.014, "282326", steps=3)
                    if 0 < j < count:
                        out.tube(tip, (a, b, h - 0.12), 0.015, "282326", steps=3)
                        out.tube(
                            (a, b, h - 0.11),
                            (a, b, h - 0.33),
                            0.105,
                            "ffb842",
                            0.12,
                            8,
                            "amber" if j % 2 else "glow",
                        )
                        out.tube(
                            (a, b, h - 0.33), (a, b, h - 0.41), 0.061, "971e0e", 0.02
                        )
                    old = tip


def fire_escape(out, point, box, middle, base, rise, levels):
    """Landings and open steel flights on upper floors of older blocks."""
    lo, hi = middle - 1.95, middle + 1.95
    for level in range(levels):
        h = base + level * rise + 0.12
        box("Metal", lo, hi, h - 0.12, h, -1.08, 0)
        box("Metal", lo, hi, h + 0.85, h + 0.91, -1.08, -1.02)
        for j in range(18):
            a = lo + (hi - lo) * j / 17
            out.tube(
                point(a, h, -1.055),
                point(a, h + 0.85, -1.055),
                0.014,
                "302e27",
                steps=4,
            )
        for a in (lo, hi):
            out.tube(
                point(a, h + 0.88, -1.055), point(a, h + 0.88), 0.035, "302e27", steps=4
            )
            out.tube(
                point(a, h - 0.70), point(a, h - 0.11, -0.98), 0.03, "34332d", steps=4
            )
        if not level:
            continue
        for j in range(15):
            a = lo + 0.56 + j * 0.187
            z = h - rise + j * rise / 15
            box("Metal", a, a + 0.197, z - 0.041, z, -1.05, -0.25)
        for r in (-1.06, -0.24):
            for dz in (0, 0.79):
                out.tube(
                    point(lo + 0.56, h - rise + dz, r),
                    point(hi - 0.535, h + dz, r),
                    0.037,
                    "36332e",
                    steps=4,
                )


def landscape(stage, manifest, out):
    land = manifest["streetscape"]
    family = manifest["districtFamily"]
    rng = Random(land["seed"])
    if land["grass"]:
        meadow(out, rng, land)
    for t in land["trees"]:
        x, y, r = t["x"], -t["z"], t["scale"]
        if t.get("palm"):
            palm(out, rng, x, y, 7.3 * r)
        for j in range(6):
            a = j * tau / 6
            bouquet(
                out,
                rng,
                x + 0.31 * r * cos(a),
                y + 0.31 * r * sin(a),
                -0.036,
                0.25 * r,
                0.26 * r,
                12,
                j % 3 == 0,
            )
    if family == "waterfront":
        harbour(out, rng, land)
    furniture(out, rng, land, family)
    return out.save(stage)


def atlas_uv(tile, rows=4, inset=0.008):
    x, y = (tile % 4) / 4, (rows - 1 - tile // 4) / rows
    return (
        (x + inset, y + inset),
        (x + 0.25 - inset, y + inset),
        (x + 0.25 - inset, y + 1 / rows - inset),
        (x + inset, y + 1 / rows - inset),
    )


def shop(out, seed, family, tile, point, panel, box, a, b, h, H, depth, door, fascia):
    """Model a real display behind the frame with room for oblique views."""
    rng = Random(seed)
    middle = (a + b) / 2
    finish = rng.choice(WOOD)

    def shelf(u, U, z, Z, d, D, color, mat="matte"):
        if U <= u or D <= d:
            return
        corners = ((u, d), (U, d), (U, D), (u, D))
        low = [point(j, z, k) for j, k in corners]
        high = [point(j, Z, k) for j, k in corners]
        out.face(high, color, mat)
        for i in range(4):
            out.face((low[i - 1], low[i], high[i], high[i - 1]), color, mat)

    panel("Interior", a, b, h, H, depth, atlas_uv(tile))
    # Timber surrounds, recessed jambs and the full-width ceiling light.
    for pos in (a, b - 0.066):
        box("Metal", pos, pos + 0.066, h, H, -0.035, 0.09)
    box("Metal", a, b, H - 0.42, H - 0.369, -0.04, 0.02)
    panel("ShopCove", a + 0.079, b - 0.079, H - 0.112, H - 0.068, depth - 0.035)
    if door:
        mid = middle
        box("Metal", a, b, h, h + 0.19, 0.035, 0.12)
        for pos in (mid - 0.067, mid + 0.021):
            box("Brass", pos, pos + 0.042, h, h + 2.10, 0.076, 0.14)
            box("Brass", pos - 0.002, pos + 0.027, h + 0.77, h + 1.24, 0.011, 0.09)
        box("Metal", a, b, h + 2.1, h + 2.16, 0.056, 0.17)
        shelf(a + 0.08, b - 0.08, h + 0.012, h + 0.038, 0.14, depth - 0.12, "443621")
    else:
        z = h + 0.295
        shelf(a + 0.072, b - 0.072, h, z, 0.18, depth - 0.09, finish)
        shelf(a + 0.05, b - 0.05, z, z + 0.05, 0.125, depth - 0.065, "deb789")
        if tile % 4 == 2:
            for j in range(3):
                at = a + (b - a) * (0.23 + 0.27 * j)
                pos = point(at, z + 0.25, 0.33)
                out.tube(point(at, z + 0.05, 0.33), pos, 0.087, "9f5438", 0.138, 8)
                bouquet(out, rng, *pos, 0.185, rng.uniform(0.24, 0.47), 18, True)
        elif tile % 4 == 1:
            for level in range(2):
                if level:
                    z += 0.43
                    shelf(a + 0.07, b - 0.07, z, z + 0.043, 0.28, depth - 0.05, finish)
                at = a + 0.127
                while at < b - 0.22:
                    width = rng.uniform(0.053, 0.14)
                    shelf(
                        at,
                        at + width,
                        z + 0.047,
                        z + rng.uniform(0.22, 0.434),
                        rng.uniform(0.31, 0.36),
                        min(depth - 0.04, 0.54),
                        rng.choice(GOODS),
                    )
                    at += width + 0.013
        else:
            # Cup stacks, espresso tins, a small pastry case and pendant lights.
            shelf(a + 0.14, middle, z + 0.05, z + 0.23, 0.27, depth - 0.09, "382720")
            shelf(
                a + 0.135,
                middle + 0.022,
                z + 0.23,
                z + 0.265,
                0.25,
                depth - 0.09,
                "ce9062",
            )
            for j in range(4):
                u = middle + (b - middle) * (0.1 + 0.19 * j)
                out.tube(
                    point(u, z + 0.05, 0.32),
                    point(u, z + rng.uniform(0.21, 0.32), 0.32),
                    0.064,
                    rng.choice(GOODS),
                    0.069,
                    7,
                )
            for u in (a + (b - a) * 0.27, a + (b - a) * 0.73):
                low = H - 0.74 - rng.random() * 0.27
                out.tube(
                    point(u, H, 0.46), point(u, low, 0.46), 0.009, "211917", steps=3
                )
                out.tube(
                    point(u, low - 0.14, 0.46),
                    point(u, low, 0.46),
                    0.16,
                    "aa6637",
                    0.041,
                    9,
                )
                out.tube(
                    point(u, low - 0.17, 0.46),
                    point(u, low - 0.14, 0.46),
                    0.067,
                    "ffcc87",
                    0.14,
                    9,
                    "glow",
                )
        if b - a > 1.66:
            box("Metal", middle - 0.025, middle + 0.025, h, H, 0.005, 0.05)
    # A blade sign reads along the sidewalk, where a flush sign is foreshortened.
    if door and family not in ("office", "clinic", "transit") and b - a > 1.2:
        u = b - 0.025
        shelf(u - 0.022, u + 0.022, 3.38, 3.425, -1.11, 0.04, "272824")
        for d in (0.27, 0.91):
            shelf(u - 0.01, u + 0.01, 3.21, 3.42, -d - 0.01, -d + 0.01, "46362a")
        shelf(u - 0.036, u + 0.036, 2.86, 3.25, -1.06, -0.136, "272424")
        for side in (-1, 1):
            dx = u + side * 0.042
            r, s = (-1.02, -0.18) if side > 0 else (-0.18, -1.02)
            # Sign panels are batched into the same textured mesh as the fascia.
            panel(
                "Signs",
                a,
                b,
                2.90,
                3.21,
                uv=atlas_uv(tile, 6),
                custom=(
                    point(dx, 2.90, r),
                    point(dx, 2.90, s),
                    point(dx, 3.21, s),
                    point(dx, 3.21, r),
                ),
            )
    if fascia:
        panel("Signs", a - 0.055, b + 0.055, 3.10, 3.555, -0.086, atlas_uv(tile, 6))
    if not door and (
        seed % 5 != 0 or family in ("waterfront", "oldtown", "nightmarket")
    ):
        # Alternating panels of sun-faded sailcloth over a dark valance.
        color = (
            "213e3a",
            "24384b",
            "3e5032",
            "872b19",
            "245367",
            "5d3052",
            "1e5846",
            "a05420",
            "183747",
            "78402c",
            "345536",
            "92322a",
            "304355",
            "384742",
            "5f3826",
            "842919",
        )[tile]
        count = 11 if tile % 3 != 1 else 1
        for j in range(count):
            A = a - 0.145 + (b - a + 0.29) * j / count
            B = a - 0.145 + (b - a + 0.29) * (j + 1) / count
            tone = color if j % 2 == 0 else "e4d4b4"
            out.face(
                (
                    point(A, 3.06, -0.04),
                    point(B, 3.06, -0.04),
                    point(B, 2.65, -1.05),
                    point(A, 2.65, -1.05),
                ),
                tone,
            )
            out.face(
                (
                    point(A, 2.65, -1.05),
                    point(B, 2.65, -1.05),
                    point(B, 2.48, -1.05),
                    point(A, 2.48, -1.05),
                ),
                tone,
            )
        for u in (a - 0.115, b + 0.115):
            out.tube(
                point(u, 2.32, -0.04), point(u, 2.64, -1.01), 0.019, "232427", steps=4
            )
        out.tube(
            point(a - 0.14, 2.645, -1.047),
            point(b + 0.14, 2.645, -1.047),
            0.025,
            "271f1c",
            steps=4,
        )
