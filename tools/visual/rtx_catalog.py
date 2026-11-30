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


SKY_HDRIS = {
    "daylight": "kloofendal_48d_partly_cloudy_puresky.hdr",
    "midday": "qwantani_noon_puresky.hdr",
    "overcast": "overcast_soil_puresky.hdr",
    "after-rain": "kloofendal_overcast_puresky.hdr",
    "morning-mist": "kloofendal_misty_morning_puresky.hdr",
    "golden-hour": "belfast_sunset_puresky.hdr",
    "blue-hour": "qwantani_dusk_2_puresky.hdr",
    "rainy-night": "qwantani_night_puresky.hdr",
    "dry-night": "qwantani_moonrise_puresky.hdr",
    "light-snow": "snow_field_puresky.hdr",
}


def resolve_look(environment, look):
    if look:
        return look
    dom = environment["id"]
    if dom in ("night", "storm-night"):
        return "rainy-night"
    if dom == "blizzard":
        return "light-snow"
    if dom == "fog":
        return "morning-mist"
    if dom in ("wet", "storm"):
        return "after-rain"
    return "daylight"


def appearance(base, environment, look, episode_look=None):
    weather = environment.get("weather") or {}
    effective_look = resolve_look(environment, look or episode_look)
    night = effective_look in ("blue-hour", "rainy-night", "dry-night")
    wet = environment["wet"] if look not in ("after-rain", "rainy-night", "dry-night", "daylight", "midday", "overcast", "golden-hour", "blue-hour", "morning-mist", "light-snow") else (
        0.92 if look == "rainy-night" else 0.85 if look == "after-rain" else 0.0)
    snow = bool(weather.get("snow")) if not look else (look == "light-snow")
    snow_coat = 0.88 if (weather.get("snow") and not look) else 0.44 if (look == "light-snow" or snow) else 0.0
    overcast = bool(weather or wet or effective_look in ("overcast", "after-rain", "morning-mist", "light-snow"))
    rain = weather.get("rain", 0.78 if environment["id"] == "night" else 0)
    if effective_look == "rainy-night" and rain <= 0:
        rain = 0.65
    elif look == "light-snow" and rain <= 0:
        rain = 0.55
    elif look in ("daylight", "midday", "overcast", "after-rain", "morning-mist", "golden-hour", "blue-hour", "dry-night"):
        rain = 0.0

    puddle_cov = 0.72 if (rain > 0.3 and not snow) else (0.56 if wet > 0.3 else 0.0)
    style = {
        **base,
        "effectiveLook": effective_look,
        "domainId": environment["id"],
        "skyHdri": SKY_HDRIS.get(effective_look, "kloofendal_48d_partly_cloudy_puresky.hdr"),
        "wetness": float(wet),
        "puddleCoverage": float(puddle_cov),
        "rainIntensity": float(rain if not snow else 0.0),
        "wetRoadRoughness": .68 - .55 * wet,
        "dryRoadTint": .29 * (1 - wet),
        "snowCoat": float(snow_coat),
        "sunIntensity": 0,
    }
    if not night:
        style.update(sky=[.70,.79,.93], skyIntensity=225 if overcast else 155, horizonIntensity=74,
                     streetlightIntensity=0, headlightIntensity=0,
                     exposure={"iso":200, "aperture":4.0, "seconds":1/56},
                     sunIntensity=0 if overcast else 800, sunAngle=1.2,
                     sunColor=[1.0,.92,.80], sunRotation=[42,-24,0])
        style["overcastSky"] = overcast
    if effective_look == "midday":
        style.update(sunIntensity=1150, sunRotation=[17,-18,0])
    elif effective_look == "golden-hour":
        style.update(sunIntensity=680, sunRotation=[74,-42,0], sunColor=[1.0,.65,.35], sunAngle=2.4)
    elif effective_look == "blue-hour":
        style.update(sky=[.34,.51,.92], skyIntensity=13, horizonIntensity=2.5, streetlightIntensity=1600)
    visibility = weather.get("visibility", 0)
    if look == "morning-mist":
        visibility = 28
    elif look == "after-rain":
        visibility = 70
    elif look == "rainy-night":
        visibility = 45
    elif look == "light-snow":
        visibility = 42
    elif look in ("daylight", "midday", "overcast", "golden-hour", "blue-hour", "dry-night"):
        visibility = 0
    elif not visibility and wet:
        visibility = 55
    if rain or visibility:
        if effective_look == "morning-mist":
            haze = [.76, .82, .88]
            scatter = 0.80 if environment["id"] != "fog" else 0.94
            start_dist = 4.5 if environment["id"] != "fog" else 1.5
            visibility = min(visibility or 22, 18 if environment["id"] != "fog" else 7.5)
        elif effective_look == "light-snow":
            haze = [.82, .87, .93]
            scatter = 0.56 if environment["id"] != "blizzard" else 0.88
            start_dist = 10.0 if environment["id"] != "blizzard" else 2.5
            visibility = min(visibility or 36, 36 if environment["id"] != "blizzard" else 10.5)
        elif night:
            haze = [.09, .12, .19]
            scatter = weather.get("scatter", 0.45 if rain else 0.24)
            start_dist = 6.0
        else:
            haze = environment["haze"]
            scatter = weather.get("scatter", 0.34)
            start_dist = 2.0 if environment["id"] == "fog" else 10.0
        style["atmosphere"] = {
            "visibility": visibility or 55,
            "scatter": scatter,
            "startDistance": start_dist,
            "heightFalloff": 0.020 if effective_look == "morning-mist" else 0.018,
            "rain": rain, "snow": snow, "wind": weather.get("wind", .05 if rain else .02), "haze": haze,
        }
    return style


def material_handles(stage):
    handles = {kind: UsdShade.Material.Define(stage, f"/Materials/Surface_{kind}") for kind in range(29)}
    for name in ("VehicleHeadlight", "VehicleTaillight"):
        handles[name] = UsdShade.Material.Define(stage, f"/Materials/{name}")
    return handles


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
        props_manifest = VISUAL / "urban-kit/props-manifest.json"
        if props_manifest.is_file():
            digest.update(props_manifest.read_bytes())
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
        style = appearance(self.base, dynamic["environment"], state.get("look"), state.get("episodeLook"))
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
