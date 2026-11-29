"""Compose CityNav layouts, traffic and visual settings into a resident RTX stage."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image
from pxr import UsdShade


REPO = Path(__file__).resolve().parents[2]
EXPORTER = REPO / "tools/visual/export-scene.mjs"
VISUAL = REPO / "assets/visual"
STYLE_FILE = VISUAL / "rain-junction.json"
GEOMETRY_MODULES = ("authored-street", "bistro-ground", "city", "geometry", "materials", "math", "render-layout", "scene-families",
                    "street-detail", "traffic", "urban-design", "urban-geometry", "urban-scene", "urban-traffic")


def export(*args):
    result = subprocess.check_output(["node", EXPORTER, *map(str, args)], cwd=REPO, text=True)
    return json.loads(result)


def appearance(base, environment, look):
    weather = environment.get("weather") or {}
    night = environment.get("night") if not look else look in ("blue-hour", "rainy-night", "dry-night")
    wet = environment["wet"] if look not in ("after-rain", "rainy-night", "dry-night") else float(look != "dry-night")
    snow = bool(weather.get("snow"))
    overcast = bool(weather or wet or look in ("overcast", "morning-mist", "light-snow"))
    style = {**base, "wetRoadRoughness": .68 - .55*wet, "dryRoadTint": .29*(1-wet),
             "snowCoat": .82 if snow else .37 if look == "light-snow" else 0,
             "sunIntensity": 0}
    if not night:
        style.update(sky=[.70,.79,.93], skyIntensity=225 if overcast else 155, horizonIntensity=74,
                     streetlightIntensity=0, headlightIntensity=0,
                     exposure={"iso":200, "aperture":4.0, "seconds":1/56},
                     sunIntensity=0 if overcast else 800, sunAngle=1.2,
                     sunColor=[1.0,.92,.80], sunRotation=[42,-24,0])
        style["overcastSky"] = overcast
    if look == "midday":
        style.update(sunIntensity=1150, sunRotation=[17,-18,0])
    elif look == "golden-hour":
        style.update(sunIntensity=680, sunRotation=[74,-42,0], sunColor=[1.0,.65,.35], sunAngle=2.4)
    elif look == "blue-hour":
        style.update(sky=[.34,.51,.92], skyIntensity=13, horizonIntensity=2.5, streetlightIntensity=1600)
    rain = weather.get("rain", .78 if environment["id"] == "night" else 0)
    visibility = weather.get("visibility", 22 if look == "morning-mist" else 55 if wet else 0)
    if rain or visibility:
        haze = [.102,.143,.215] if night else environment["haze"]
        style["atmosphere"] = {
            "visibility": visibility or 55,
            "scatter": weather.get("scatter", .40 if look == "morning-mist" else .16),
            "rain": rain, "snow": snow, "wind": weather.get("wind", .03), "haze": haze,
        }
    return style


def material_handles(stage):
    return {kind: UsdShade.Material.Define(stage, f"/Materials/Surface_{kind}") for kind in range(29)}


class Catalog:
    def __init__(self, runtime, tools):
        self.tools = tools
        self.base = json.loads(STYLE_FILE.read_text())
        self.street_kit = VISUAL / "street-kit/manifest.json"
        self.has_street_kit = self.street_kit.is_file()
        self.prototypes = None
        digest = hashlib.blake2s(digest_size=8)
        modules = [REPO / f"src/{name}.mjs" for name in GEOMETRY_MODULES]
        assets = [REPO / "assets/leaves.webp", VISUAL / "casual-walker.f32.gz",
                  *sorted((VISUAL / "vehicles").glob("*.f32.gz"))]
        for path in [*modules, *assets, Path(__file__), EXPORTER, Path(__file__).with_name("rtx-stage.py"), STYLE_FILE]:
            digest.update(path.read_bytes())
        digest.update(Path(__file__).with_name("urban_district.py").read_bytes())
        if self.has_street_kit:
            digest.update(self.street_kit.read_bytes())
        people = VISUAL / "people/manifest.json"
        if people.is_file():
            digest.update(people.read_bytes())
        self.cache = runtime / "catalog" / digest.hexdigest()
        self.cache.mkdir(parents=True, exist_ok=True)
        self.leaves = self.cache / "foliage.png"
        if not self.leaves.is_file():
            with TemporaryDirectory(dir=self.cache) as temporary:
                image = Path(temporary) / self.leaves.name
                with Image.open(REPO / "assets/leaves.webp") as source:
                    source.convert("RGBA").save(image)
                os.replace(image, self.leaves)

    def layout(self, scene):
        root = self.cache / "layouts" / scene
        stage_file, manifest_file = root / "layout.usdc", root / "layout.json"
        if not manifest_file.is_file():
            root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self.cache) as temporary:
                temp = Path(temporary)
                options = ("--street-kit",) if self.has_street_kit else ()
                bundle = export(scene, temp, "--layout", "--frontage", *options)
                stage = self.tools["new_stage"](root / f".layout-{temp.name}.usdc")
                self.tools["static_meshes"](stage, bundle, self.base, temp, material_handles(stage))
                stage.GetRootLayer().Save()
                pending_stage = Path(stage.GetRootLayer().realPath)
                del stage
                os.replace(pending_stage, stage_file)
                packed = temp / "layout.json"
                packed.write_text(json.dumps(bundle))
                os.replace(packed, manifest_file)
        return stage_file, json.loads(manifest_file.read_text())

    def models(self):
        root = self.cache / "models"
        stage_file, manifest_file = root / "actors.usdc", root / "actors.json"
        if self.prototypes is None:
            if not manifest_file.is_file():
                root.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=self.cache) as temporary:
                    temp = Path(temporary)
                    bundle = export("--models", temp)
                    stage = self.tools["new_stage"](temp / "actors.usdc")
                    self.tools["library_scope"](stage)
                    prototypes = self.tools["actor_prototypes"](stage, bundle, temp, material_handles(stage))
                    stage.GetRootLayer().Save()
                    del stage
                    os.replace(temp / "actors.usdc", stage_file)
                    packed = temp / "actors.json"
                    packed.write_text(json.dumps(prototypes))
                    os.replace(packed, manifest_file)
            self.prototypes = json.loads(manifest_file.read_text())
        return stage_file, self.prototypes

    def compose(self, target, state):
        layout, bundle = self.layout(state["scene"])
        models, prototypes = self.models()
        dynamic = export("--roster", state["episodeId"], state["seed"], state["domain"])
        bundle["instances"] = dynamic["instances"]
        style = appearance(self.base, dynamic["environment"], state.get("look"))
        style["streetKit"] = self.has_street_kit
        style["urbanDesign"] = bool(bundle.get("districtDesign"))
        if bundle.get("nativeDistrict") and not style.get("headlightIntensity"):
            style["exposure"]["iso"] = 810
            style["skyIntensity"] *= 3.0
        stage = self.tools["new_stage"](target)
        stage.GetRootLayer().subLayerPaths = [os.path.relpath(path, target.parent) for path in (layout, models)]
        self.tools["camera_and_materials"](stage, style, self.leaves)
        self.tools["finish"](stage, bundle, style, prototypes)
        return bundle, style
