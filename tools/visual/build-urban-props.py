"""Build clean, properly proportioned urban USD props, street furniture & cyclist in Blender."""
import argparse
from importlib.machinery import SourceFileLoader
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector


def make_material(name, color, roughness=0.45, metallic=0.0, emission=None, emission_strength=0.0, alpha=1.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if alpha < 0.999 and "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def add_box(parts, name, center, size, mat, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=center, rotation=rot)
    obj = bpy.context.object
    obj.name = name
    obj.scale = size
    obj.data.materials.append(mat)
    parts.append(obj)
    return obj


def add_cyl(parts, name, loc, r1, r2, depth, verts, mat, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cone_add(
        vertices=verts, radius1=r1, radius2=r2, depth=depth, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(mat)
    parts.append(obj)
    return obj


def add_tube(parts, name, p0, p1, radius, verts, mat):
    v0, v1 = Vector(p0), Vector(p1)
    d = v1 - v0
    if d.length < 1e-5:
        return None
    mid = (v0 + v1) * 0.5
    quat = Vector((0, 0, 1)).rotation_difference(d.normalized())
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=d.length, location=mid)
    obj = bpy.context.object
    obj.name = name
    obj.rotation_euler = quat.to_euler()
    obj.data.materials.append(mat)
    parts.append(obj)
    return obj


def add_sphere(parts, name, loc, scale, mat, segs=10, rings=6):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segs, ring_count=rings, radius=1.0, location=loc)
    obj = bpy.context.object
    obj.name = name
    obj.scale = scale if isinstance(scale, (tuple, list)) else (scale, scale, scale)
    obj.data.materials.append(mat)
    parts.append(obj)
    return obj


def build_streetlamp(street, target):
    """Build a crisp 4.7m architectural city streetlamp normalized to [0,1]^3."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    iron = make_material("StreetlampIron", (0.045, 0.050, 0.055), roughness=0.38, metallic=0.85)
    accent = make_material("StreetlampAccent", (0.085, 0.092, 0.098), roughness=0.30, metallic=0.90)
    glass = make_material("StreetlampEmissive", (1.0, 0.90, 0.72), roughness=0.14, metallic=0.0,
                          emission=(1.0, 0.72, 0.36), emission_strength=1.0)
    parts = []

    add_cyl(parts, "PlinthBase", (0, 0, 0.06), 0.165, 0.155, 0.12, 12, iron)
    add_cyl(parts, "PlinthBody", (0, 0, 0.44), 0.132, 0.102, 0.68, 12, iron)
    add_cyl(parts, "PlinthCollar", (0, 0, 0.82), 0.118, 0.075, 0.14, 16, accent)
    add_cyl(parts, "PoleShaft", (0, 0, 2.70), 0.066, 0.044, 3.70, 16, iron)
    add_cyl(parts, "TopCollar", (0, 0, 4.46), 0.068, 0.058, 0.10, 16, accent)
    add_cyl(parts, "Finial", (0, 0, 4.62), 0.046, 0.008, 0.22, 12, accent)

    arm_pts = [
        (0.0, 0.00, 4.30),
        (0.0, 0.12, 4.44),
        (0.0, 0.26, 4.54),
        (0.0, 0.40, 4.59),
        (0.0, 0.54, 4.58),
    ]
    for idx in range(len(arm_pts) - 1):
        add_tube(parts, f"Arm{idx}", arm_pts[idx], arm_pts[idx + 1], 0.024, 10, iron)
    add_tube(parts, "ArmBrace", (0, 0.02, 4.02), (0, 0.30, 4.52), 0.014, 8, accent)

    add_cyl(parts, "HoodCap", (0, 0.56, 4.58), 0.20, 0.06, 0.08, 16, iron)
    add_cyl(parts, "HoodRim", (0, 0.56, 4.52), 0.22, 0.20, 0.05, 16, accent)
    add_cyl(parts, "Diffuser", (0, 0.56, 4.45), 0.145, 0.185, 0.11, 16, glass)
    return street.export(target / "streetlamp.usdc", parts)


def build_bus_shelter(street, target):
    """Architectural urban transit shelter: steel frame, glass panels, bench, illuminated map box."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    steel = make_material("ShelterSteel", (0.065, 0.075, 0.085), roughness=0.34, metallic=0.84)
    trim = make_material("ShelterTrim", (0.14, 0.16, 0.18), roughness=0.28, metallic=0.88)
    wood = make_material("ShelterWood", (0.36, 0.22, 0.12), roughness=0.68, metallic=0.0)
    glass = make_material("ShelterGlass", (0.09, 0.15, 0.18), roughness=0.06, metallic=0.10)
    ad = make_material("ShelterAd", (0.94, 0.91, 0.84), roughness=0.20, metallic=0.0,
                       emission=(0.85, 0.80, 0.68), emission_strength=1.4)
    accent = make_material("ShelterTransitBlue", (0.08, 0.26, 0.44), roughness=0.38, metallic=0.20)
    parts = []

    w, d, h = 3.20, 1.38, 2.52
    # Rear steel posts & front cantilevered overhang
    for x in (-w * 0.46, 0.0, w * 0.46):
        add_box(parts, f"RearPost_{x:.1f}", (x, d * 0.42, h * 0.49), (0.09, 0.09, h * 0.98), steel)
        add_box(parts, f"RoofArm_{x:.1f}", (x, 0.02, h - 0.08), (0.07, d * 0.96, 0.08), steel)
    # Left wind-screen front post & right lightbox housing
    add_box(parts, "LeftFrontPost", (-w * 0.46, -d * 0.36, h * 0.49), (0.08, 0.08, h * 0.98), steel)
    # Sleek cantilevered roof deck + aluminum fascia edge + transit blue sign band
    add_box(parts, "RoofDeck", (0.0, -0.02, h - 0.02), (w + 0.24, d + 0.22, 0.08), steel)
    add_box(parts, "RoofFascia", (0.0, -d * 0.56, h - 0.02), (w + 0.26, 0.05, 0.13), accent)
    add_box(parts, "RoofSkylight", (0.0, -0.02, h + 0.025), (w - 0.20, d - 0.24, 0.02), glass)
    # Rear glass wind-panels (2 bays) + bottom kickrail
    add_box(parts, "BackKickRail", (-0.36, d * 0.42, 0.18), (w * 0.72, 0.05, 0.06), trim)
    add_box(parts, "BackTopRail", (-0.36, d * 0.42, h - 0.20), (w * 0.72, 0.05, 0.06), trim)
    add_box(parts, "BackGlassL", (-w * 0.23, d * 0.42, h * 0.50), (w * 0.42, 0.025, h - 0.44), glass)
    add_box(parts, "BackGlassR", (w * 0.14, d * 0.42, h * 0.50), (w * 0.28, 0.025, h - 0.44), glass)
    # Left glass side panel
    add_box(parts, "LeftGlass", (-w * 0.46, 0.03, h * 0.50), (0.025, d * 0.72, h - 0.44), glass)
    # Right illuminated route-map & transit timetable lightbox
    add_box(parts, "AdFrame", (w * 0.44, 0.02, h * 0.49), (0.14, d * 0.82, h - 0.36), steel)
    add_box(parts, "AdFaceOut", (w * 0.515, 0.02, h * 0.50), (0.02, d * 0.70, h - 0.56), ad)
    add_box(parts, "AdFaceIn", (w * 0.365, 0.02, h * 0.50), (0.02, d * 0.70, h - 0.56), ad)
    # Integrated timber slat bench
    for sx in (-0.95, 0.15):
        add_box(parts, f"BenchLeg_{sx:.1f}", (sx, 0.18, 0.22), (0.06, 0.38, 0.44), steel)
    for idx, dy in enumerate((0.04, 0.18, 0.32)):
        add_box(parts, f"BenchSlat_{idx}", (-0.40, dy, 0.45), (1.75, 0.11, 0.042), wood)
    add_box(parts, "BenchBack", (-0.40, 0.37, 0.72), (1.75, 0.04, 0.18), wood)
    return street.export(target / "bus_shelter.usdc", parts)


def build_market_stall(street, target):
    """Neighborhood street market stall with striped canopy, timber counter & produce crates."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    timber = make_material("StallTimber", (0.34, 0.21, 0.11), roughness=0.76, metallic=0.0)
    crate_wood = make_material("StallCrate", (0.48, 0.34, 0.20), roughness=0.80, metallic=0.0)
    stripe_a = make_material("StallCanopyRed", (0.42, 0.10, 0.07), roughness=0.88, metallic=0.0)
    stripe_b = make_material("StallCanopyCream", (0.82, 0.77, 0.66), roughness=0.88, metallic=0.0)
    slate = make_material("StallChalkboard", (0.07, 0.08, 0.08), roughness=0.86, metallic=0.0)
    apples = make_material("ProduceRed", (0.46, 0.07, 0.05), roughness=0.42, metallic=0.0)
    oranges = make_material("ProduceOrange", (0.68, 0.26, 0.04), roughness=0.48, metallic=0.0)
    greens = make_material("ProduceGreen", (0.14, 0.34, 0.10), roughness=0.58, metallic=0.0)
    lemons = make_material("ProduceYellow", (0.72, 0.56, 0.08), roughness=0.46, metallic=0.0)
    parts = []

    w, d, h = 2.55, 1.62, 2.48
    # 4 corner timber posts
    for px in (-w * 0.46, w * 0.46):
        add_box(parts, f"FrontPost_{px:.1f}", (px, -d * 0.42, (h - 0.18) * 0.5), (0.08, 0.08, h - 0.18), timber)
        add_box(parts, f"RearPost_{px:.1f}", (px, d * 0.42, h * 0.5), (0.08, 0.08, h), timber)
    # Cross beams
    add_box(parts, "TopFrontBeam", (0, -d * 0.42, h - 0.20), (w * 0.96, 0.07, 0.07), timber)
    add_box(parts, "TopRearBeam", (0, d * 0.42, h - 0.04), (w * 0.96, 0.07, 0.07), timber)
    # Striped sloped canopy (8 alternating panels) + front hanging valance
    n_stripes = 8
    sw = (w + 0.30) / n_stripes
    tilt = math.atan2(0.24, d + 0.34)
    for i in range(n_stripes):
        sx = -(w + 0.30) * 0.5 + (i + 0.5) * sw
        mat = stripe_a if i % 2 == 0 else stripe_b
        add_box(parts, f"Canopy_{i}", (sx, 0.0, h - 0.08), (sw + 0.002, d + 0.36, 0.035), mat, rot=(-tilt, 0, 0))
        add_box(parts, f"Valance_{i}", (sx, -(d + 0.32) * 0.5, h - 0.31), (sw + 0.002, 0.025, 0.24), mat)
    # Wooden counter table & lower shelf + modesty skirt
    add_box(parts, "CounterTop", (0, -0.05, 0.84), (w * 0.94, d * 0.66, 0.06), timber)
    add_box(parts, "LowerShelf", (0, -0.05, 0.28), (w * 0.90, d * 0.60, 0.05), timber)
    add_box(parts, "FrontSkirt", (0, -d * 0.36, 0.56), (w * 0.90, 0.04, 0.54), crate_wood)
    # Produce crates on the counter with colorful fruit/vegetable clusters
    produce_mats = (apples, oranges, greens, lemons)
    for idx, cx in enumerate((-0.82, -0.28, 0.28, 0.82)):
        add_box(parts, f"Crate_{idx}", (cx, -0.08, 0.96), (0.44, 0.36, 0.16), crate_wood, rot=(0.14, 0, 0))
        pmat = produce_mats[idx]
        for gx in (-0.11, 0.0, 0.11):
            for gy in (-0.07, 0.06):
                add_sphere(parts, f"Fruit_{idx}_{gx:.2f}_{gy:.2f}",
                           (cx + gx, -0.08 + gy, 1.05 + (0.02 if gx == 0 else 0.0)), 0.058, pmat, segs=8, rings=5)
    # Chalkboard price sign on counter corner
    add_box(parts, "PriceFrame", (0.95, 0.22, 1.08), (0.36, 0.035, 0.44), timber, rot=(-0.15, 0, -0.2))
    add_box(parts, "PriceSlate", (0.95, 0.20, 1.08), (0.30, 0.02, 0.36), slate, rot=(-0.15, 0, -0.2))
    return street.export(target / "market_stall.usdc", parts)


def build_cafe_table(street, target):
    """Outdoor bistro table, 2 tucked chairs, and central canvas patio umbrella."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    iron = make_material("CafeIron", (0.06, 0.065, 0.07), roughness=0.35, metallic=0.85)
    marble = make_material("CafeTableTop", (0.82, 0.79, 0.73), roughness=0.22, metallic=0.0)
    wood = make_material("CafeWood", (0.38, 0.24, 0.13), roughness=0.62, metallic=0.0)
    canopy = make_material("CafeUmbrella", (0.78, 0.74, 0.64), roughness=0.86, metallic=0.0)
    cup = make_material("CafeCup", (0.90, 0.89, 0.86), roughness=0.18, metallic=0.0)
    parts = []

    # Table pedestal & round top
    add_cyl(parts, "TableBase", (0, 0, 0.03), 0.26, 0.16, 0.06, 12, iron)
    add_cyl(parts, "TableStem", (0, 0, 0.39), 0.035, 0.032, 0.70, 10, iron)
    add_cyl(parts, "TableTop", (0, 0, 0.75), 0.42, 0.42, 0.04, 16, marble)
    add_cyl(parts, "TableRim", (0, 0, 0.745), 0.43, 0.43, 0.025, 16, iron)
    # 2 espresso cups
    add_cyl(parts, "Cup1", (-0.16, 0.10, 0.805), 0.032, 0.038, 0.065, 8, cup)
    add_cyl(parts, "Cup2", (0.14, -0.12, 0.805), 0.032, 0.038, 0.065, 8, cup)
    # 2 bistro chairs tucked neatly on +/-X sides
    for side in (-1, 1):
        cx = side * 0.56
        add_box(parts, f"ChairSeat_{side}", (cx, 0, 0.45), (0.36, 0.36, 0.035), wood)
        add_box(parts, f"ChairBack_{side}", (cx + side * 0.17, 0, 0.68), (0.035, 0.34, 0.42), wood)
        for lx in (-0.15, 0.15):
            for ly in (-0.15, 0.15):
                add_cyl(parts, f"ChairLeg_{side}_{lx:.1f}_{ly:.1f}", (cx + lx, ly, 0.225), 0.015, 0.015, 0.45, 6, iron)
    # Patio umbrella pole & 8-sided pitched canopy
    add_cyl(parts, "UmbrellaPole", (0, 0, 1.48), 0.024, 0.022, 1.56, 10, wood)
    add_cyl(parts, "UmbrellaCanopy", (0, 0, 2.22), 0.95, 0.06, 0.36, 8, canopy)
    add_cyl(parts, "UmbrellaFinial", (0, 0, 2.43), 0.035, 0.015, 0.08, 8, wood)
    return street.export(target / "cafe_table.usdc", parts)


def build_kiosk(street, target):
    """Urban newsstand / coffee kiosk with recessed service window, cornice & warm glow."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    body = make_material("KioskGreen", (0.08, 0.17, 0.14), roughness=0.42, metallic=0.35)
    trim = make_material("KioskTrim", (0.05, 0.06, 0.065), roughness=0.34, metallic=0.82)
    brass = make_material("KioskBrass", (0.52, 0.38, 0.18), roughness=0.28, metallic=0.85)
    wood = make_material("KioskCounter", (0.42, 0.26, 0.14), roughness=0.58, metallic=0.0)
    glass = make_material("KioskGlass", (0.07, 0.11, 0.13), roughness=0.06, metallic=0.10)
    interior = make_material("KioskGlow", (0.95, 0.80, 0.56), roughness=0.40, metallic=0.0,
                             emission=(0.95, 0.72, 0.42), emission_strength=2.2)
    parts = []

    w, d = 2.40, 1.68
    # Base plinth & lower paneled body (0 -> 0.96m)
    add_box(parts, "Plinth", (0, 0, 0.08), (w + 0.08, d + 0.08, 0.16), trim)
    add_box(parts, "LowerBody", (0, 0, 0.56), (w, d, 0.84), body)
    # Recessed upper enclosure + warm interior glow + corner pilasters
    add_box(parts, "UpperCore", (0, 0.08, 1.62), (w - 0.18, d - 0.22, 1.28), interior)
    for px in (-w * 0.47, w * 0.47):
        for py in (-d * 0.46, d * 0.46):
            add_box(parts, f"CornerPil_{px:.1f}_{py:.1f}", (px, py, 1.60), (0.14, 0.14, 1.32), body)
    # Rear & side upper walls
    add_box(parts, "RearWall", (0, d * 0.45, 1.60), (w - 0.10, 0.10, 1.32), body)
    # Front service glass + mullions + wooden counter ledge
    add_box(parts, "FrontGlass", (0, -d * 0.44, 1.62), (w - 0.30, 0.03, 1.18), glass)
    for mx in (-0.42, 0.42):
        add_box(parts, f"Mullion_{mx:.1f}", (mx, -d * 0.45, 1.62), (0.04, 0.05, 1.22), trim)
    add_box(parts, "ServiceCounter", (0, -d * 0.54, 0.98), (w - 0.12, 0.26, 0.06), wood)
    # Overhanging stepped cornice roof + brass fascia trim
    add_box(parts, "Fascia", (0, 0, 2.34), (w + 0.24, d + 0.24, 0.22), trim)
    add_box(parts, "BrassTrim", (0, -d * 0.56, 2.34), (w + 0.25, 0.03, 0.05), brass)
    add_box(parts, "RoofCap", (0, 0, 2.54), (w + 0.34, d + 0.34, 0.18), body)
    # Front magazine display rack
    add_box(parts, "MagRack", (-0.52, -d * 0.52, 0.52), (0.82, 0.10, 0.56), trim)
    add_box(parts, "MagCover1", (-0.70, -d * 0.56, 0.55), (0.20, 0.03, 0.28), brass)
    add_box(parts, "MagCover2", (-0.36, -d * 0.56, 0.55), (0.20, 0.03, 0.28), interior)
    return street.export(target / "kiosk.usdc", parts)


def build_bike_rack(street, target):
    """Tubular steel bike rack with 4 inverted-U hoops + 1 parked commuter bicycle."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    steel = make_material("RackSteel", (0.12, 0.14, 0.15), roughness=0.32, metallic=0.88)
    rubber = make_material("BikeTire", (0.05, 0.055, 0.06), roughness=0.72, metallic=0.0)
    frame = make_material("BikeFrameBlue", (0.10, 0.24, 0.42), roughness=0.28, metallic=0.55)
    chrome = make_material("BikeChrome", (0.62, 0.65, 0.68), roughness=0.20, metallic=0.92)
    parts = []

    # Base rails
    for ry in (-0.28, 0.28):
        add_box(parts, f"BaseRail_{ry:.1f}", (0, ry, 0.02), (2.10, 0.06, 0.035), steel)
    # 4 inverted-U hoops
    for idx, hx in enumerate((-0.84, -0.28, 0.28, 0.84)):
        add_tube(parts, f"HoopL_{idx}", (hx, -0.26, 0.03), (hx, -0.26, 0.78), 0.024, 8, steel)
        add_tube(parts, f"HoopR_{idx}", (hx, 0.26, 0.03), (hx, 0.26, 0.78), 0.024, 8, steel)
        add_tube(parts, f"HoopT_{idx}", (hx, -0.26, 0.78), (hx, 0.26, 0.78), 0.024, 8, steel)
    # 1 parked bicycle leaned cleanly alongside hoop 1 (x = -0.18)
    bx = -0.16
    for wy in (-0.42, 0.42):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=0.30, minor_radius=0.028, major_segments=18, minor_segments=8,
            location=(bx, wy, 0.328), rotation=(0, math.pi / 2, 0))
        wheel = bpy.context.object
        wheel.name = f"ParkedTire_{wy:.1f}"
        wheel.data.materials.append(rubber)
        parts.append(wheel)
        add_cyl(parts, f"ParkedHub_{wy:.1f}", (bx, wy, 0.328), 0.03, 0.03, 0.07, 8, chrome, rot=(0, math.pi / 2, 0))
    # Diamond bike frame
    add_tube(parts, "BFrame1", (bx, -0.42, 0.33), (bx, -0.22, 0.82), 0.016, 6, frame)
    add_tube(parts, "BFrame2", (bx, -0.22, 0.82), (bx, 0.20, 0.78), 0.016, 6, frame)
    add_tube(parts, "BFrame3", (bx, 0.20, 0.78), (bx, 0.42, 0.33), 0.014, 6, frame)
    add_tube(parts, "BFrame4", (bx, 0.06, 0.34), (bx, -0.22, 0.82), 0.016, 6, frame)
    add_tube(parts, "BFrame5", (bx, 0.06, 0.34), (bx, 0.20, 0.88), 0.016, 6, frame)
    add_tube(parts, "BHandlebar", (bx - 0.24, -0.24, 0.89), (bx + 0.24, -0.24, 0.89), 0.015, 6, chrome)
    add_box(parts, "BSaddle", (bx, 0.22, 0.90), (0.11, 0.24, 0.045), rubber)
    return street.export(target / "bike_rack.usdc", parts)


def build_bollard(street, target):
    """Architectural cast-iron street bollard with reflective silver collar."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    iron = make_material("BollardIron", (0.055, 0.062, 0.068), roughness=0.36, metallic=0.86)
    reflect = make_material("BollardReflect", (0.88, 0.86, 0.78), roughness=0.18, metallic=0.45,
                            emission=(0.45, 0.42, 0.32), emission_strength=0.35)
    parts = []
    add_cyl(parts, "BaseFlange", (0, 0, 0.03), 0.115, 0.105, 0.06, 12, iron)
    add_cyl(parts, "Body", (0, 0, 0.42), 0.088, 0.080, 0.72, 14, iron)
    add_cyl(parts, "ReflectBand", (0, 0, 0.68), 0.084, 0.083, 0.075, 14, reflect)
    add_sphere(parts, "DomeCap", (0, 0, 0.78), (0.080, 0.080, 0.072), iron, segs=12, rings=6)
    return street.export(target / "bollard.usdc", parts)


def build_utility_box(street, target):
    """Municipal traffic-controller / telecom cabinet on concrete plinth."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    concrete = make_material("UtilPlinth", (0.52, 0.51, 0.49), roughness=0.85, metallic=0.0)
    cabinet = make_material("UtilCabinet", (0.36, 0.40, 0.38), roughness=0.46, metallic=0.55)
    dark = make_material("UtilVent", (0.09, 0.10, 0.10), roughness=0.50, metallic=0.75)
    warn = make_material("UtilWarn", (0.86, 0.66, 0.10), roughness=0.35, metallic=0.0)
    parts = []
    add_box(parts, "Plinth", (0, 0, 0.08), (0.98, 0.58, 0.16), concrete)
    add_box(parts, "Body", (0, 0, 0.76), (0.92, 0.52, 1.20), cabinet)
    add_box(parts, "RainCap", (0, 0, 1.38), (0.98, 0.58, 0.06), cabinet)
    add_box(parts, "DoorSeam", (0, -0.265, 0.76), (0.015, 0.015, 1.10), dark)
    add_box(parts, "HandleL", (-0.06, -0.275, 0.80), (0.025, 0.03, 0.14), dark)
    add_box(parts, "HandleR", (0.06, -0.275, 0.80), (0.025, 0.03, 0.14), dark)
    for vz in (0.34, 0.40, 0.46, 1.12, 1.18):
        add_box(parts, f"Vent_{vz:.2f}", (0.24, -0.265, vz), (0.28, 0.015, 0.022), dark)
    add_box(parts, "WarningBadge", (-0.25, -0.266, 0.98), (0.12, 0.01, 0.12), warn, rot=(0, math.pi / 4, 0))
    return street.export(target / "utility_box.usdc", parts)


def build_traffic_cone(street, target):
    """High-visibility orange traffic safety cone with dual white reflective collars."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rubber = make_material("ConeBase", (0.05, 0.052, 0.055), roughness=0.78, metallic=0.0)
    orange = make_material("ConeOrange", (0.88, 0.24, 0.03), roughness=0.42, metallic=0.0)
    white = make_material("ConeReflect", (0.94, 0.94, 0.92), roughness=0.22, metallic=0.10,
                          emission=(0.35, 0.35, 0.35), emission_strength=0.25)
    parts = []
    add_box(parts, "Base", (0, 0, 0.025), (0.36, 0.36, 0.05), rubber)
    add_cyl(parts, "LowerCone", (0, 0, 0.18), 0.135, 0.105, 0.26, 14, orange)
    add_cyl(parts, "Band1", (0, 0, 0.35), 0.104, 0.092, 0.09, 14, white)
    add_cyl(parts, "MidCone", (0, 0, 0.445), 0.091, 0.080, 0.10, 14, orange)
    add_cyl(parts, "Band2", (0, 0, 0.54), 0.079, 0.067, 0.09, 14, white)
    add_cyl(parts, "TopCone", (0, 0, 0.65), 0.066, 0.044, 0.14, 14, orange)
    return street.export(target / "traffic_cone.usdc", parts)


def build_barricade(street, target):
    """Striped red/white construction A-frame barricade with dual amber hazard beacons."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    steel = make_material("BarricadeSteel", (0.14, 0.15, 0.16), roughness=0.45, metallic=0.78)
    red = make_material("BarricadeOrange", (0.82, 0.16, 0.04), roughness=0.44, metallic=0.0)
    white = make_material("BarricadeWhite", (0.92, 0.91, 0.87), roughness=0.38, metallic=0.0)
    beacon = make_material("HazardBeacon", (1.0, 0.62, 0.06), roughness=0.16, metallic=0.0,
                           emission=(1.0, 0.58, 0.05), emission_strength=3.2)
    parts = []
    # A-frame steel legs at both ends
    for lx in (-0.86, 0.86):
        add_tube(parts, f"LegF_{lx:.1f}", (lx, -0.25, 0.0), (lx, -0.02, 1.04), 0.022, 6, steel)
        add_tube(parts, f"LegB_{lx:.1f}", (lx, 0.25, 0.0), (lx, 0.02, 1.04), 0.022, 6, steel)
        add_box(parts, f"FootF_{lx:.1f}", (lx, 0.0, 0.02), (0.06, 0.54, 0.035), steel)
    # 2 striped horizontal hazard boards (8 alternating segments)
    seg_w = 2.00 / 8
    for bz in (0.48, 0.88):
        for i in range(8):
            sx = -1.00 + (i + 0.5) * seg_w
            mat = red if (i + (1 if bz > 0.6 else 0)) % 2 == 0 else white
            add_box(parts, f"Board_{bz:.1f}_{i}", (sx, 0.0, bz), (seg_w + 0.002, 0.055, 0.22), mat)
    # Dual amber warning beacons on top
    for bx in (-0.72, 0.72):
        add_box(parts, f"BeaconBase_{bx:.1f}", (bx, 0, 1.04), (0.10, 0.09, 0.08), steel)
        add_cyl(parts, f"BeaconLens_{bx:.1f}", (bx, 0, 1.13), 0.045, 0.040, 0.11, 10, beacon)
    return street.export(target / "barricade.usdc", parts)


def build_container(street, target):
    """Corrugated steel works/shipping container with corner castings & locking rods."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    body = make_material("ContainerRustRed", (0.42, 0.16, 0.10), roughness=0.58, metallic=0.42)
    frame = make_material("ContainerFrame", (0.28, 0.11, 0.08), roughness=0.52, metallic=0.55)
    steel = make_material("ContainerHardware", (0.44, 0.46, 0.48), roughness=0.35, metallic=0.88)
    parts = []
    w, d, h = 4.00, 2.40, 2.42
    add_box(parts, "Core", (0, 0, h * 0.5), (w - 0.12, d - 0.12, h - 0.06), body)
    # Structural corner columns & top/bottom rails
    for px in (-w * 0.48, w * 0.48):
        for py in (-d * 0.48, d * 0.48):
            add_box(parts, f"Col_{px:.1f}_{py:.1f}", (px, py, h * 0.5), (0.16, 0.16, h), frame)
    for pz in (0.07, h - 0.07):
        add_box(parts, f"RailF_{pz:.1f}", (0, -d * 0.48, pz), (w, 0.14, 0.14), frame)
        add_box(parts, f"RailB_{pz:.1f}", (0, d * 0.48, pz), (w, 0.14, 0.14), frame)
    # Side corrugation ribs
    for i in range(11):
        rx = -w * 0.40 + i * (w * 0.80 / 10)
        add_box(parts, f"RibF_{i}", (rx, -d * 0.48, h * 0.5), (0.12, 0.06, h - 0.24), body)
        add_box(parts, f"RibB_{i}", (rx, d * 0.48, h * 0.5), (0.12, 0.06, h - 0.24), body)
    # End cargo door frames, dark door seam & vertical locking bars on both ends
    dark = make_material("ContainerSeam", (0.06, 0.065, 0.07), roughness=0.60, metallic=0.40)
    for sx in (-1, 1):
        ex = sx * w * 0.485
        add_box(parts, f"DoorSeam_{sx}", (ex, 0.0, h * 0.5), (0.04, 0.03, h - 0.22), dark)
        for ry in (-0.75, -0.42, 0.42, 0.75):
            add_tube(parts, f"LockBar_{sx}_{ry:.2f}", (ex + sx * 0.025, ry, 0.18), (ex + sx * 0.025, ry, h - 0.18), 0.022, 6, steel)
        for rz in (0.45, h * 0.5, h - 0.45):
            add_box(parts, f"EndRib_{sx}_{rz:.2f}", (ex, 0.0, rz), (0.04, d - 0.28, 0.06), frame)
    return street.export(target / "container.usdc", parts)


def build_shop_board(street, target):
    """Wooden sidewalk A-frame cafe chalkboard menu board."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    wood = make_material("BoardWood", (0.34, 0.21, 0.11), roughness=0.68, metallic=0.0)
    slate = make_material("BoardSlate", (0.055, 0.062, 0.065), roughness=0.88, metallic=0.0)
    chalk = make_material("BoardChalk", (0.90, 0.87, 0.78), roughness=0.90, metallic=0.0)
    parts = []
    tilt = 0.20
    for side in (-1, 1):
        y = side * 0.10
        add_box(parts, f"Frame_{side}", (0, y, 0.46), (0.54, 0.035, 0.90), wood, rot=(side * tilt, 0, 0))
        add_box(parts, f"Slate_{side}", (0, y + side * 0.016, 0.50), (0.44, 0.015, 0.66), slate, rot=(side * tilt, 0, 0))
        for cz, cw in ((0.68, 0.30), (0.56, 0.24), (0.46, 0.28), (0.36, 0.20)):
            add_box(parts, f"Chalk_{side}_{cz:.2f}", (0, y + side * 0.025, cz), (cw, 0.008, 0.025), chalk,
                    rot=(side * tilt, 0, 0))
    return street.export(target / "shop_board.usdc", parts)


def build_cyclist(street, target, frame_only=False):
    """Detailed commuter bicycle + seated urban cyclist (forward along +Y, origin at ground center)."""
    if not frame_only:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    tire = make_material("CyclistTire", (0.045, 0.048, 0.052), roughness=0.72, metallic=0.0)
    rim = make_material("CyclistRim", (0.58, 0.62, 0.65), roughness=0.22, metallic=0.90)
    frame = make_material("CyclistFrame", (0.10, 0.26, 0.38), roughness=0.26, metallic=0.60)
    jacket = make_material("CyclistJacket", (0.18, 0.32, 0.44), roughness=0.72, metallic=0.0)
    pants = make_material("CyclistPants", (0.09, 0.11, 0.14), roughness=0.78, metallic=0.0)
    skin = make_material("CyclistSkin", (0.64, 0.46, 0.36), roughness=0.52, metallic=0.0)
    helmet = make_material("CyclistHelmet", (0.84, 0.85, 0.82), roughness=0.24, metallic=0.08)
    pack = make_material("CyclistBackpack", (0.14, 0.15, 0.16), roughness=0.76, metallic=0.0)
    headlamp = make_material("CyclistHeadlamp", (1.0, 0.96, 0.86), roughness=0.12, metallic=0.0,
                             emission=(1.0, 0.94, 0.80), emission_strength=6.0)
    taillamp = make_material("CyclistTaillamp", (1.0, 0.08, 0.04), roughness=0.14, metallic=0.0,
                             emission=(1.0, 0.06, 0.03), emission_strength=5.0)
    parts = []

    # Front (+Y) and rear (-Y) wheels with hubs & slim spokes
    for wy in (0.56, -0.56):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=0.31, minor_radius=0.028, major_segments=22, minor_segments=8,
            location=(0, wy, 0.338), rotation=(0, math.pi / 2, 0))
        wobj = bpy.context.object
        wobj.name = f"Wheel_{wy:.2f}"
        wobj.data.materials.append(tire)
        parts.append(wobj)
        bpy.ops.mesh.primitive_torus_add(
            major_radius=0.282, minor_radius=0.012, major_segments=22, minor_segments=6,
            location=(0, wy, 0.338), rotation=(0, math.pi / 2, 0))
        robj = bpy.context.object
        robj.name = f"Rim_{wy:.2f}"
        robj.data.materials.append(rim)
        parts.append(robj)
        add_cyl(parts, f"Hub_{wy:.2f}", (0, wy, 0.338), 0.028, 0.028, 0.075, 10, rim, rot=(0, math.pi / 2, 0))
        for k in range(6):
            ang = k * math.pi / 6
            dy, dz = math.cos(ang) * 0.28, math.sin(ang) * 0.28
            add_tube(parts, f"Spoke_{wy:.2f}_{k}", (0, wy - dy, 0.338 - dz), (0, wy + dy, 0.338 + dz), 0.004, 4, rim)

    # Commuter bicycle diamond frame, fork, handlebars, saddle, pedals, lights
    add_tube(parts, "ForkL", (-0.04, 0.56, 0.34), (-0.02, 0.34, 0.78), 0.015, 6, frame)
    add_tube(parts, "ForkR", (0.04, 0.56, 0.34), (0.02, 0.34, 0.78), 0.015, 6, frame)
    add_tube(parts, "HeadTube", (0, 0.34, 0.78), (0, 0.28, 0.94), 0.019, 8, frame)
    add_tube(parts, "TopTube", (0, 0.31, 0.85), (0, -0.22, 0.80), 0.018, 8, frame)
    add_tube(parts, "DownTube", (0, 0.33, 0.79), (0, -0.06, 0.34), 0.020, 8, frame)
    add_tube(parts, "SeatTube", (0, -0.06, 0.34), (0, -0.24, 0.94), 0.018, 8, frame)
    add_tube(parts, "SeatStayL", (-0.04, -0.56, 0.34), (-0.02, -0.22, 0.80), 0.012, 6, frame)
    add_tube(parts, "SeatStayR", (0.04, -0.56, 0.34), (0.02, -0.22, 0.80), 0.012, 6, frame)
    add_tube(parts, "ChainStayL", (-0.04, -0.56, 0.34), (-0.03, -0.06, 0.34), 0.012, 6, frame)
    add_tube(parts, "ChainStayR", (0.04, -0.56, 0.34), (0.03, -0.06, 0.34), 0.012, 6, frame)
    add_tube(parts, "Handlebar", (-0.28, 0.26, 0.95), (0.28, 0.26, 0.95), 0.015, 8, rim)
    add_box(parts, "Saddle", (0, -0.24, 0.96), (0.13, 0.25, 0.05), tire)
    add_box(parts, "Headlamp", (0, 0.35, 0.90), (0.05, 0.06, 0.045), headlamp)
    add_box(parts, "Taillamp", (0, -0.35, 0.88), (0.045, 0.04, 0.055), taillamp)

    if frame_only:
        return parts

    # Seated urban cyclist (realistic lean forward, helmet, backpack, legs on pedals)
    add_sphere(parts, "Pelvis", (0, -0.20, 1.02), (0.145, 0.115, 0.105), pants, segs=12, rings=8)
    add_sphere(parts, "Torso", (0, -0.04, 1.24), (0.165, 0.125, 0.24), jacket, segs=12, rings=8)
    add_box(parts, "Backpack", (0, -0.18, 1.27), (0.25, 0.14, 0.34), pack, rot=(0.42, 0, 0))
    add_tube(parts, "Neck", (0, 0.07, 1.42), (0, 0.12, 1.50), 0.048, 8, skin)
    add_sphere(parts, "Head", (0, 0.14, 1.56), (0.095, 0.108, 0.118), skin, segs=12, rings=8)
    add_sphere(parts, "Helmet", (0, 0.13, 1.61), (0.115, 0.135, 0.088), helmet, segs=12, rings=8)
    for side in (-1, 1):
        # Arms reaching to handlebars
        sh = (side * 0.175, 0.04, 1.36)
        el = (side * 0.22, 0.16, 1.14)
        hd = (side * 0.24, 0.26, 0.95)
        add_sphere(parts, f"Shoulder_{side}", sh, 0.062, jacket, segs=8, rings=6)
        add_tube(parts, f"UpperArm_{side}", sh, el, 0.048, 8, jacket)
        add_tube(parts, f"Forearm_{side}", el, hd, 0.038, 8, jacket)
        add_sphere(parts, f"Hand_{side}", hd, 0.036, skin, segs=8, rings=6)
        # Legs pedaling (asymmetric left-up, right-down for natural cycling pose)
        hip = (side * 0.095, -0.20, 1.00)
        knee = (side * 0.115, 0.05 if side < 0 else -0.02, 0.72 if side < 0 else 0.56)
        foot = (side * 0.11, -0.02 if side < 0 else -0.12, 0.44 if side < 0 else 0.24)
        add_tube(parts, f"Thigh_{side}", hip, knee, 0.068, 8, pants)
        add_tube(parts, f"Calf_{side}", knee, foot, 0.050, 8, pants)
        add_box(parts, f"Shoe_{side}", (foot[0], foot[1] + 0.04, foot[2] - 0.02), (0.09, 0.22, 0.07), tire)

    # Export keeping real metric dimensions centered at (x=0, y=0, z_min=0) for /Library/Cyclist!
    street.choose(parts)
    parts[0].data = parts[0].data.copy()
    bpy.ops.object.join()
    mesh = bpy.context.object
    mesh.name = "cyclist"
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    low = Vector(tuple(min(point[i] for point in mesh.bound_box) for i in range(3)))
    high = Vector(tuple(max(point[i] for point in mesh.bound_box) for i in range(3)))
    mesh.data.transform(Matrix.Translation((0.0, 0.0, -low.z)))
    mesh.data.update()
    out = target / "cyclist.usdc"
    bpy.ops.wm.usd_export(
        filepath=str(out), selected_objects_only=True, export_materials=True, root_prim_path="/Actor",
        export_cameras=False, export_lights=False, generate_preview_surface=True, export_textures=False,
        relative_paths=True, overwrite_textures=False,
    )
    mesh.data.calc_loop_triangles()
    return {"dimensions": list(high - low), "triangles": len(mesh.data.loop_triangles)}


def build_model_asset(street, source, target, name, out_name, max_tris=14000, clear_alpha=False, keep=None):
    loaded = street.load(source, name)
    objs = [obj for obj_name, obj in loaded.items() if keep is None or keep(obj_name)]
    street.choose(objs)
    if len(objs) > 1:
        bpy.ops.object.join()
    obj = bpy.context.object
    obj.data.calc_loop_triangles()
    tri_count = len(obj.data.loop_triangles)
    if tri_count > max_tris:
        mod = obj.modifiers.new("LOD", "DECIMATE")
        mod.ratio = max_tris / tri_count
        bpy.ops.object.modifier_apply(modifier=mod.name)
    if clear_alpha:
        for mat in obj.data.materials:
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            if bsdf and "Alpha" in bsdf.inputs:
                alpha = bsdf.inputs["Alpha"]
                for link in list(alpha.links):
                    mat.node_tree.links.remove(link)
                alpha.default_value = 1.0
    return street.export(target / out_name, [obj])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(".eden/streets/source/urban"))
    parser.add_argument("--target", type=Path, default=Path("assets/visual/urban-kit"))
    parser.add_argument("--only-procedural", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    source = args.source.resolve()
    target = args.target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    street = SourceFileLoader("street_build", str(Path(__file__).with_name("build-street-kit.py"))).load_module()

    manifest_path = target / "props-manifest.json"
    info = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
    info["streetlamp"] = build_streetlamp(street, target) | {"file": "streetlamp.usdc"}
    info["bus_shelter"] = build_bus_shelter(street, target) | {"file": "bus_shelter.usdc"}
    info["market_stall"] = build_market_stall(street, target) | {"file": "market_stall.usdc"}
    info["cafe_table"] = build_cafe_table(street, target) | {"file": "cafe_table.usdc"}
    info["kiosk"] = build_kiosk(street, target) | {"file": "kiosk.usdc"}
    info["bike_rack"] = build_bike_rack(street, target) | {"file": "bike_rack.usdc"}
    info["bollard"] = build_bollard(street, target) | {"file": "bollard.usdc"}
    info["utility_box"] = build_utility_box(street, target) | {"file": "utility_box.usdc"}
    info["traffic_cone"] = build_traffic_cone(street, target) | {"file": "traffic_cone.usdc"}
    info["barricade"] = build_barricade(street, target) | {"file": "barricade.usdc"}
    info["container"] = build_container(street, target) | {"file": "container.usdc"}
    info["shop_board"] = build_shop_board(street, target) | {"file": "shop_board.usdc"}
    info["cyclist"] = build_cyclist(street, target) | {"file": "cyclist.usdc"}

    if not args.only_procedural:
        if (source / "island_tree_02/island_tree_02_1k.gltf").is_file() and not (target / "tree-base-2.usdc").is_file():
            info["tree2_base"] = build_model_asset(street, source, target, "island_tree_02", "tree-base-2.usdc",
                                                   max_tris=35000, clear_alpha=True) | {"file": "tree-base-2.usdc"}
        if (source / "fire_hydrant/fire_hydrant_1k.gltf").is_file() and not (target / "hydrant.usdc").is_file():
            info["hydrant"] = build_model_asset(street, source, target, "fire_hydrant", "hydrant.usdc",
                                                max_tris=5000, keep=lambda n: not n.endswith("_aged")) | {"file": "hydrant.usdc"}
        if (source / "fern_02/fern_02_1k.gltf").is_file() and not (target / "fern.usdc").is_file():
            info["fern"] = build_model_asset(street, source, target, "fern_02", "fern.usdc",
                                             max_tris=4000, keep=lambda n: n == "fern_02_b") | {"file": "fern.usdc"}
        if (source / "exterior_aircon_unit/exterior_aircon_unit_1k.gltf").is_file() and not (target / "ac-unit.usdc").is_file():
            info["ac_unit"] = build_model_asset(street, source, target, "exterior_aircon_unit", "ac-unit.usdc",
                                                max_tris=4000, keep=lambda n: n == "exterior_aircon_unit") | {"file": "ac-unit.usdc"}

    manifest_path.write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info, indent=2), flush=True)


if __name__ == "__main__":
    main()
