"""Render CityNav snapshots in one resident Unreal Editor; PNG sensors or JPEG preview."""
import json
import os
from pathlib import Path
import runpy
import socket
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np

from fast_jpeg import JpegEncoder
from fast_png import PngEncoder
from rtx_catalog import Catalog, resolve_look
from unreal_assets import adapt_stage, unpack_asset


WIDTH, HEIGHT = 960, 540

# Physically calibrated lighting, HDRI sky exposure, shadow bounce, and ACES post-process
# for all 10 CityNav visual styles across synthetic city layouts.
SYNTHETIC_LOOKS = {
    "daylight": {
        "exposure": -0.18, "filmSlope": 0.86, "filmToe": 0.46, "filmShoulder": 0.24,
        "whiteTemp": 6500, "saturation": 1.04, "contrast": 1.02,
        "shadowGamma": 1.04, "midtoneGamma": 1.01, "gain": [1.01, 1.00, 0.99],
        "bloom": 0.18, "bloomThreshold": 1.4, "vignette": 0.14,
        "sunLux": 980.0, "sunPitch": -39.0, "sunYaw": -38.0, "sunAngle": 1.3,
        "sunColor": [1.0, 0.94, 0.84],
        "fillLux": 170.0, "fillColor": [0.76, 0.88, 1.0],
        "sideLux": 85.0, "sidePitch": -36.0, "sideColor": [0.82, 0.90, 1.0],
        "skyIntensity": 1.75, "skyLightTint": [0.96, 0.98, 1.02],
        "skyDomeExposure": 84.0, "skyDomeTint": [1.0, 1.02, 1.05], "skyYaw": 0.8,
        "horizonColor": [0.70, 0.82, 0.95], "horizonMix": 0.24,
        "baseFogDensity": 0.0018, "baseFogStart": 32.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "midday": {
        "exposure": -0.26, "filmSlope": 0.88, "filmToe": 0.48, "filmShoulder": 0.24,
        "whiteTemp": 6300, "saturation": 1.05, "contrast": 1.04,
        "shadowGamma": 1.03, "midtoneGamma": 1.01, "gain": [1.02, 1.01, 0.99],
        "bloom": 0.16, "bloomThreshold": 1.6, "vignette": 0.14,
        "sunLux": 1380.0, "sunPitch": -68.0, "sunYaw": -22.0, "sunAngle": 0.85,
        "sunColor": [1.0, 0.97, 0.91],
        "fillLux": 190.0, "fillColor": [0.74, 0.87, 1.0],
        "sideLux": 92.0, "sidePitch": -42.0, "sideColor": [0.84, 0.90, 1.0],
        "skyIntensity": 1.85, "skyLightTint": [0.95, 0.98, 1.02],
        "skyDomeExposure": 92.0, "skyDomeTint": [1.0, 1.02, 1.06], "skyYaw": 0.3,
        "horizonColor": [0.74, 0.85, 0.96], "horizonMix": 0.22,
        "baseFogDensity": 0.0014, "baseFogStart": 36.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "overcast": {
        "exposure": -0.06, "filmSlope": 0.82, "filmToe": 0.42, "filmShoulder": 0.26,
        "whiteTemp": 6900, "saturation": 0.92, "contrast": 0.98,
        "shadowGamma": 1.05, "midtoneGamma": 1.00, "gain": [0.99, 1.00, 1.02],
        "bloom": 0.14, "bloomThreshold": 1.5, "vignette": 0.14,
        "sunLux": 140.0, "sunPitch": -48.0, "sunYaw": -30.0, "sunAngle": 18.0,
        "sunColor": [0.92, 0.95, 1.0],
        "fillLux": 265.0, "fillColor": [0.88, 0.92, 0.98],
        "sideLux": 150.0, "sidePitch": -34.0, "sideColor": [0.90, 0.93, 0.97],
        "skyIntensity": 2.35, "skyLightTint": [0.94, 0.96, 1.0],
        "skyDomeExposure": 76.0, "skyDomeTint": [0.96, 0.98, 1.02], "skyYaw": 0.4,
        "horizonColor": [0.72, 0.76, 0.81], "horizonMix": 0.34,
        "baseFogDensity": 0.0028, "baseFogStart": 24.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "after-rain": {
        "exposure": -0.14, "filmSlope": 0.85, "filmToe": 0.44, "filmShoulder": 0.24,
        "whiteTemp": 7050, "saturation": 1.06, "contrast": 1.04,
        "shadowGamma": 1.04, "midtoneGamma": 1.01, "gain": [0.97, 1.00, 1.04],
        "bloom": 0.26, "bloomThreshold": 1.2, "vignette": 0.16,
        "sunLux": 280.0, "sunPitch": -34.0, "sunYaw": -52.0, "sunAngle": 9.5,
        "sunColor": [0.96, 0.97, 1.0],
        "fillLux": 215.0, "fillColor": [0.80, 0.89, 1.0],
        "sideLux": 120.0, "sidePitch": -32.0, "sideColor": [0.82, 0.89, 0.98],
        "skyIntensity": 2.15, "skyLightTint": [0.90, 0.95, 1.02],
        "skyDomeExposure": 72.0, "skyDomeTint": [0.92, 0.96, 1.04], "skyYaw": 1.1,
        "horizonColor": [0.64, 0.72, 0.80], "horizonMix": 0.30,
        "baseFogDensity": 0.0032, "baseFogStart": 20.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "morning-mist": {
        "exposure": 0.02, "filmSlope": 0.80, "filmToe": 0.40, "filmShoulder": 0.26,
        "whiteTemp": 7200, "saturation": 0.92, "contrast": 0.94,
        "shadowGamma": 1.06, "midtoneGamma": 1.02, "gain": [0.98, 1.01, 1.05],
        "bloom": 0.34, "bloomThreshold": 1.0, "vignette": 0.12,
        "sunLux": 520.0, "sunPitch": -16.0, "sunYaw": -25.0, "sunAngle": 7.0,
        "sunColor": [1.0, 0.88, 0.72],
        "fillLux": 235.0, "fillColor": [0.80, 0.90, 1.0],
        "sideLux": 130.0, "sidePitch": -32.0, "sideColor": [0.84, 0.92, 1.0],
        "skyIntensity": 2.15, "skyLightTint": [0.92, 0.97, 1.04],
        "skyDomeExposure": 78.0, "skyDomeTint": [0.96, 1.00, 1.05], "skyYaw": 1.4,
        "horizonColor": [0.78, 0.85, 0.92], "horizonMix": 0.55,
        "baseFogDensity": 0.0140, "baseFogStart": 6.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "golden-hour": {
        "exposure": -0.22, "filmSlope": 0.85, "filmToe": 0.44, "filmShoulder": 0.25,
        "whiteTemp": 5350, "saturation": 1.12, "contrast": 1.04,
        "shadowGamma": 1.06, "midtoneGamma": 1.02, "gain": [1.09, 0.98, 0.89],
        "bloom": 0.42, "bloomThreshold": 0.95, "vignette": 0.18,
        "sunLux": 1320.0, "sunPitch": -13.0, "sunYaw": -16.0, "sunAngle": 2.6,
        "sunColor": [1.0, 0.50, 0.16],
        "fillLux": 135.0, "fillColor": [0.70, 0.74, 1.0],
        "sideLux": 78.0, "sidePitch": -26.0, "sideColor": [0.82, 0.72, 0.92],
        "skyIntensity": 1.38, "skyLightTint": [1.06, 0.90, 0.84],
        "skyDomeExposure": 58.0, "skyDomeTint": [1.14, 0.94, 0.82], "skyYaw": 2.2,
        "horizonColor": [0.96, 0.56, 0.30], "horizonMix": 0.34,
        "baseFogDensity": 0.0032, "baseFogStart": 20.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "blue-hour": {
        "exposure": -1.32, "filmSlope": 0.84, "filmToe": 0.44, "filmShoulder": 0.24,
        "whiteTemp": 7800, "saturation": 1.10, "contrast": 1.05,
        "shadowGamma": 1.06, "midtoneGamma": 1.02, "gain": [0.88, 0.96, 1.14],
        "bloom": 0.56, "bloomThreshold": 0.82, "vignette": 0.20,
        "sunLux": 0.0, "sunPitch": -8.0, "sunYaw": -75.0, "sunAngle": 8.0,
        "sunColor": [0.55, 0.70, 1.0],
        "fillLux": 2.2, "fillColor": [0.22, 0.45, 1.0],
        "sideLux": 1.4, "sidePitch": -28.0, "sideColor": [0.26, 0.48, 0.98],
        "skyIntensity": 0.22, "skyLightTint": [0.52, 0.72, 1.14],
        "skyDomeExposure": 2.2, "skyDomeTint": [0.64, 0.82, 1.20], "skyYaw": 1.8,
        "horizonColor": [0.14, 0.26, 0.52], "horizonMix": 0.34,
        "baseFogDensity": 0.0042, "baseFogStart": 14.0,
        "practicalLumens": 5200.0, "lampColor": [1.0, 0.62, 0.26],
        "shadowedStreetLights": 2, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
    "rainy-night": {
        "exposure": -1.68, "filmSlope": 0.86, "filmToe": 0.46, "filmShoulder": 0.24,
        "whiteTemp": 6800, "saturation": 1.10, "contrast": 1.06,
        "shadowGamma": 1.07, "midtoneGamma": 1.02, "gain": [0.95, 0.99, 1.08],
        "bloom": 0.68, "bloomThreshold": 0.72, "vignette": 0.22,
        "sunLux": 0.0, "sunPitch": -36.0, "sunYaw": -45.0, "sunAngle": 6.0,
        "sunColor": [0.45, 0.60, 0.92],
        "fillLux": 0.68, "fillColor": [0.24, 0.40, 0.88],
        "sideLux": 0.48, "sidePitch": -26.0, "sideColor": [0.30, 0.45, 0.84],
        "skyIntensity": 0.085, "skyLightTint": [0.52, 0.68, 1.05],
        "skyDomeExposure": 0.48, "skyDomeTint": [0.58, 0.74, 1.08], "skyYaw": 0.5,
        "horizonColor": [0.05, 0.08, 0.16], "horizonMix": 0.36,
        "baseFogDensity": 0.0055, "baseFogStart": 10.0,
        "practicalLumens": 9200.0, "lampColor": [1.0, 0.64, 0.28],
        "shadowedStreetLights": 2, "legacyLampScale": 0.0, "headlightLumens": 1150.0,
    },
    "dry-night": {
        "exposure": -1.64, "filmSlope": 0.85, "filmToe": 0.46, "filmShoulder": 0.24,
        "whiteTemp": 6100, "saturation": 1.05, "contrast": 1.04,
        "shadowGamma": 1.07, "midtoneGamma": 1.02, "gain": [1.05, 1.00, 0.94],
        "bloom": 0.62, "bloomThreshold": 0.76, "vignette": 0.21,
        "sunLux": 0.0, "sunPitch": -42.0, "sunYaw": -35.0, "sunAngle": 4.0,
        "sunColor": [0.55, 0.68, 0.90],
        "fillLux": 0.62, "fillColor": [0.36, 0.46, 0.74],
        "sideLux": 0.44, "sidePitch": -28.0, "sideColor": [0.46, 0.46, 0.64],
        "skyIntensity": 0.075, "skyLightTint": [0.62, 0.70, 0.94],
        "skyDomeExposure": 0.40, "skyDomeTint": [0.68, 0.76, 0.96], "skyYaw": 0.9,
        "horizonColor": [0.06, 0.08, 0.14], "horizonMix": 0.30,
        "baseFogDensity": 0.0032, "baseFogStart": 16.0,
        "practicalLumens": 8800.0, "lampColor": [1.0, 0.66, 0.30],
        "shadowedStreetLights": 2, "legacyLampScale": 0.0, "headlightLumens": 1050.0,
    },
    "light-snow": {
        "exposure": -0.06, "filmSlope": 0.82, "filmToe": 0.42, "filmShoulder": 0.26,
        "whiteTemp": 7550, "saturation": 0.90, "contrast": 0.98,
        "shadowGamma": 1.04, "midtoneGamma": 1.00, "gain": [0.96, 1.00, 1.06],
        "bloom": 0.22, "bloomThreshold": 1.35, "vignette": 0.12,
        "sunLux": 220.0, "sunPitch": -32.0, "sunYaw": -45.0, "sunAngle": 14.0,
        "sunColor": [0.92, 0.96, 1.0],
        "fillLux": 270.0, "fillColor": [0.84, 0.92, 1.0],
        "sideLux": 150.0, "sidePitch": -36.0, "sideColor": [0.86, 0.93, 1.0],
        "skyIntensity": 2.25, "skyLightTint": [0.92, 0.96, 1.04],
        "skyDomeExposure": 78.0, "skyDomeTint": [0.96, 0.99, 1.04], "skyYaw": 0.6,
        "horizonColor": [0.80, 0.86, 0.93], "horizonMix": 0.42,
        "baseFogDensity": 0.0055, "baseFogStart": 12.0,
        "practicalLumens": 0.0, "shadowedStreetLights": 0, "legacyLampScale": 0.0, "headlightLumens": 0.0,
    },
}


def receive(stream, limit):
    header = stream.read(4)
    if len(header) != 4:
        raise RuntimeError("Unreal Editor closed the capture socket")
    length, = struct.unpack("<I", header)
    if not 0 < length <= limit:
        raise RuntimeError("Unreal Editor returned invalid frame metadata")
    data = stream.read(length)
    if len(data) != length:
        raise RuntimeError("Unreal Editor returned incomplete frame metadata")
    return json.loads(data)


def launch(editor, runtime, fd, work_dir=None):
    wdir = work_dir or runtime
    gpu = os.environ.get("CUDA_VISIBLE_DEVICES", "0").split(",")[0]
    env = {**os.environ, "CITYNAV_UE_PIPE": str(fd),
           "XDG_CACHE_HOME": str(wdir / "xdg-cache"), "XDG_CONFIG_HOME": str(wdir / "xdg-config"),
           "XDG_DATA_HOME": str(wdir / "xdg-data"), "XDG_RUNTIME_DIR": str(wdir / "xdg-runtime"),
           "TMPDIR": str(wdir / "tmp"), "UE-LocalDataCachePath": str(runtime / "ddc"),
           "UE-SharedDataCachePath": "None", "__GL_SHADER_DISK_CACHE_PATH": str(wdir / "xdg-cache")}
    icd = Path("/etc/vulkan/icd.d/nvidia_icd.json")
    if icd.is_file() and "VK_DRIVER_FILES" not in env:
        env["VK_DRIVER_FILES"] = str(icd)
    args = [editor, runtime / "project/CityNavUE.uproject", "-RenderOffscreen", "-Vulkan", "-SM6", "-ForceRes",
            "-ResX=960", "-ResY=540", "-nosplash", "-unattended", "-nosound", "-nop4", "-nocrashreports",
            "-nosendanalytics", "-DisablePython", "-NoShaderCompileWorkerCrash", "-NoLiveCoding", "-ddc=CityNavLocal",
            "-corelimit=12",
            "-SaveVulkanPSOCacheOnExit", "-NoTraceServer", "-traceautostart=0", "-NoMessaging",
            "-LogCmds=LogAssetRegistry Warning,LogModuleManager Warning,LogUnixPlatformFile Error",
            f"-LocalDataCachePath={runtime / 'ddc'}",
            f"-UserDir={wdir / 'user'}", f"-abslog={wdir / 'user/Saved/Logs/CityNavBridge.log'}"]
    if gpu.isdigit():
        args.append(f"-graphicsadapter={gpu}")
    if os.getuid() == 0:
        args[:0] = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", "--pdeathsig", "TERM", "--"]
    with (wdir / "editor-console.log").open("wb") as log:
        return subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=(fd,))


def reply(meta, image=b"", depth=b""):
    sys.stdout.buffer.write(("CITYNAV " + json.dumps(meta, separators=(",", ":")) + "\n").encode())
    if image:
        sys.stdout.buffer.write(image)
    if depth:
        sys.stdout.buffer.write(depth)
    sys.stdout.buffer.flush()


def capture(connection, stream, message):
    content = json.dumps(message, separators=(",", ":")).encode()
    connection.sendall(struct.pack("<I", len(content)) + content)
    result = receive(stream, 65536)
    if result.get("error") or result.get("invalid"):
        return result, None, None
    if result["bytes"] != WIDTH * HEIGHT * 4:
        raise RuntimeError("Unreal capture returned an unexpected pixel format")
    raw = stream.read(result["bytes"])
    if len(raw) != result["bytes"]:
        raise RuntimeError("Unreal capture ended before the full frame arrived")
    depth_raw = None
    depth_bytes = int(result.get("depthBytes") or 0)
    if depth_bytes > 0:
        depth_raw = stream.read(depth_bytes)
        if len(depth_raw) != depth_bytes:
            raise RuntimeError("Unreal capture ended before the depth buffer arrived")
    return result, raw, depth_raw


def presentation_lighting(look, options, style):
    """Set scene lights and surface wetness before capturing the camera."""
    # Keep UE's baseline aerial perspective. Use a single precipitation pass
    # driven by the simulation clock instead of UE world time.
    options.pop("atmosphere", None)
    if look in ("rainy-night", "after-rain"):
        style.update(wetness=1.0, puddleCoverage=.94, wetRoadRoughness=.09)
    if look == "light-snow":
        style.update(snowCoat=max(style.get("snowCoat", 0), .65))
    if "sceneLook" not in options:
        return
    profile = options["sceneLook"]
    if look == "golden-hour":
        profile.update(sunPitch=-6.6, sunYaw=-164., sunColor=[1.,.53,.20], sunLux=1120.,
                       whiteTemp=6100, gain=[1.,1.,1.], sideLux=55.)
    elif look == "after-rain" and not style.get("rainIntensity"):
        profile.update(sunPitch=-23., sunLux=780., sunAngle=2., sunColor=[1.,.87,.67])
    elif look in ("dry-night", "blue-hour", "rainy-night"):
        profile.update(practicalLumens=13200., headlightLumens=1900.,
                       lampColor=[1.,.53,.21], bloom=.54, shadowedStreetLights=4)
        profile["fillLux"] *= 1.35
        profile["sideLux"] *= 1.3


def scene_options(target, bundle, style, state, district_looks):
    dense = bool(bundle.get("nativeDistrict"))
    night = style["headlightIntensity"] > 0
    exposure = {**style["exposure"], "iso": 470 if dense else 320} if not night else style["exposure"]
    options = {"stage": str(target), "instances": bundle["instances"], "posts": bundle["posts"],
               "seed": state["seed"], "exposure": exposure, "night": night, "denseDistrict": dense,
               "overcast": bool(style.get("overcastSky"))}
    if style.get("atmosphere"):
        options["atmosphere"] = style["atmosphere"]
    if bundle.get("nativeDistrict") == district_looks.get("asset") and dense:
        look = style.get("effectiveLook")
        if not look:
            look = {"outdoor": "daylight", "ideal": "daylight", "storm-night": "rainy-night"}.get(state["domain"])
        profile = district_looks["looks"].get(look)
        if profile is not None:
            options["districtLook"] = profile
            if profile.get("practicalLumens"):
                options["streetFixtures"] = district_looks["streetFixtures"]
    else:
        effective = style.get("effectiveLook", "daylight")
        profile = dict(SYNTHETIC_LOOKS.get(effective, SYNTHETIC_LOOKS["daylight"]))
        dom = state.get("domain", "outdoor")
        if not state.get("look"):
            if dom == "storm":
                profile["sunLux"] = 90.0
                profile["exposure"] = -0.18
                profile["skyDomeExposure"] = 24.0
                profile["bloom"] = 0.28
            elif dom == "blizzard":
                profile["sunLux"] = 120.0
                profile["exposure"] = -0.10
                profile["skyDomeExposure"] = 30.0
            elif dom == "fog":
                profile["sunLux"] = 180.0
                profile["exposure"] = 0.04
            elif dom == "storm-night":
                profile["practicalLumens"] = 12500.0
                profile["headlightLumens"] = 3200.0
                profile["bloom"] = 0.62
        options["sceneLook"] = profile
        if profile.get("practicalLumens", 0) > 0 and bundle.get("lamps"):
            options["streetFixtures"] = [
                {"position": [float(lamp[0]), float(lamp[2] if len(lamp) > 2 else 4.45),
                              float(lamp[1] + (lamp[3] if len(lamp) > 3 else -0.56))],
                 "range": 16.5}
                for lamp in bundle["lamps"]
            ]
    if state.get("presentation") == "cinematic":
        presentation_lighting(style["effectiveLook"], options, style)
    return options


def main():
    editor, runtime, usd_runtime = map(Path, sys.argv[1:4])
    active = Path(os.environ["CITYNAV_STAGE_DIR"])
    active.chmod(0o711)
    catalog = Catalog(usd_runtime, runpy.run_path(str(Path(__file__).with_name("rtx-stage.py"))))
    assets = Path(__file__).resolve().parents[2] / "assets/visual"
    look_file = assets / "ue-bistro-look.json"
    district_looks = json.loads(look_file.read_text())
    look_stamp = look_file.stat().st_mtime_ns
    storefronts = [unpack_asset(assets / name, runtime / "assets")
                  for name in catalog.base.get("storefronts", ())]
    inst_name = os.environ.get("CITYNAV_UE_INSTANCE", "").strip()
    if inst_name:
        work_dir = runtime / "instances" / inst_name
        for rel in ("xdg-cache", "xdg-config", "xdg-data", "xdg-runtime", "tmp", "jpeg-cache", "user/Saved/Logs"):
            (work_dir / rel).mkdir(parents=True, exist_ok=True)
        (work_dir / "xdg-runtime").chmod(0o700)
        if os.getuid() == 0:
            for p in [work_dir, work_dir / "user", work_dir / "user/Saved"] + [
                work_dir / r for r in ("xdg-cache", "xdg-config", "xdg-data", "xdg-runtime", "tmp", "jpeg-cache", "user/Saved/Logs")
            ]:
                os.chown(p, 65534, 65534)
    else:
        work_dir = runtime
    encoder = PngEncoder()
    jpeg = JpegEncoder(work_dir / "jpeg-cache")
    connection, child = socket.socketpair()
    try:
        with child:
            process = launch(editor, runtime, child.fileno(), work_dir=work_dir)
        with connection, connection.makefile("rb") as stream:
            if not receive(stream, 65536).get("ready"):
                raise RuntimeError("Unreal capture module did not become ready")
            reply({"ready": True})
            context = current = None
            district_warmed = False
            try:
                for line in sys.stdin:
                    job = json.loads(line)
                    start = time.perf_counter()
                    state = job["state"]
                    return_depth = bool(state.get("nativeSensors"))
                    cinematic = state.get("presentation") == "cinematic"
                    if cinematic:
                        # Keep explicit overrides separate from the episode palette.
                        # The latter still carries the domain's precipitation and fog.
                        look = resolve_look({"id": state["domain"]}, state.get("look") or state.get("episodeLook"))
                        state = {**state, "nativeSensors": True}
                    stamp = look_file.stat().st_mtime_ns
                    if stamp != look_stamp:
                        district_looks = json.loads(look_file.read_text())
                        look_stamp = stamp
                    key = (state["scene"], state["episodeId"], state["seed"], state["domain"],
                           state.get("look"), state.get("episodeLook"), stamp, cinematic)
                    message = {"state": state}
                    pending = None
                    if key != context:
                        pending = TemporaryDirectory(prefix="stage-", dir=active)
                        stage_dir = Path(pending.name)
                        stage_dir.chmod(0o755)
                        target = stage_dir / "world.usdc"
                        bundle, style = catalog.compose(target, state, animate_crowd=True)
                        options = scene_options(target, bundle, style, state, district_looks)
                        options["materialProfiles"] = adapt_stage(target, bundle, style, storefronts,
                            options.get("districtLook"), runtime / "assets/decoded-textures")
                        message["open"] = options
                    composed = time.perf_counter()
                    if pending and options["denseDistrict"] and not district_warmed:
                        # The first import populates Unreal's USD material cache before the camera is presented.
                        preflight = target.with_name("preflight.usdc")
                        os.link(target, preflight)
                        probe = {**message, "open": {**options, "stage": str(preflight)}}
                        warm, _, _ = capture(connection, stream, probe)
                        if warm.get("error") or warm.get("invalid"):
                            pending.cleanup()
                            context = None
                            reply({k: v for k, v in warm.items() if k in ("error", "invalid")} | {"id": job["id"]})
                            continue
                        district_warmed = True
                    result, raw, depth_raw = capture(connection, stream, message)
                    # On synthetic map changes, settle the first two editor ticks
                    # after USD import at the *same* simulation time and pose.
                    # This keeps streaming work out of the first driving updates.
                    settle_start = time.perf_counter()
                    if pending and not options["denseDistrict"]:
                        for _ in range(2):
                            if result.get("error") or result.get("invalid"):
                                break
                            result, raw, depth_raw = capture(connection, stream, {"state": state})
                    if result.get("error") or result.get("invalid"):
                        if pending:
                            pending.cleanup()
                        context = None
                        reply({k: v for k, v in result.items() if k in ("error", "invalid")} | {"id": job["id"]})
                        continue
                    if pending:
                        if current:
                            current.cleanup()
                        current, context = pending, key
                    mapped = time.perf_counter()
                    image_format = state.get("imageFormat", "png")
                    bgra = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 4)
                    if cinematic:
                        from street_lens import present
                        if not depth_raw:
                            raise RuntimeError("Missing display camera depth")
                        depth = np.frombuffer(depth_raw, dtype=np.float32).reshape(
                            result["depthHeight"], result["depthWidth"])
                        bgra = present(bgra, depth, state, look, native=False)
                    graded = time.perf_counter()
                    if image_format == "jpeg":
                        png = jpeg.encode(bgra, quality=92)
                    else:
                        pixels = bgra[..., 2::-1].copy()
                        png = encoder.encode(pixels)
                    end = time.perf_counter()
                    timings = {"scene": round((composed-start)*1000, 2), "state": round(result["state"], 2),
                               "renderReadback": round(result["renderReadback"], 2), image_format: round((end-graded)*1000, 2)}
                    if pending and not options["denseDistrict"]:
                        timings["scene"] = round((settle_start-start)*1000, 2)
                        timings["settle"] = round((mapped-settle_start)*1000 - result["state"] - result["renderReadback"], 2)
                    if cinematic:
                        timings["presentation"] = round((graded-mapped)*1000, 2)
                    meta = {"id": job["id"], "ms": (end-start)*1000, "timings": timings, "bytes": len(png),
                            "contentType": "image/jpeg" if image_format == "jpeg" else "image/png"}
                    depth_packet = b""
                    if return_depth and depth_raw is not None:
                        dw = int(result.get("depthWidth") or 256)
                        dh = int(result.get("depthHeight") or 144)
                        meters = np.frombuffer(depth_raw, dtype=np.float32)
                        if meters.size == dw * dh:
                            values = np.round(meters.astype(np.float64), 4)
                            native = meta["nativeSensors"] = {
                                "sampleTick": state["tick"],
                                "width": dw,
                                "height": dh,
                                "synchronous": True,
                                "depthEncoding": "meters-ue-scenedepth",
                            }
                            if state.get("packetSensors"):
                                depth_packet = values.astype("<f4").tobytes()
                                meta["nativeDepthBytes"] = len(depth_packet)
                            else:
                                native["depthMeters"] = values.tolist()
                    reply(meta, png, depth_packet)
            finally:
                if current:
                    current.cleanup()
    finally:
        encoder.close()
        connection.close()
        if "process" in locals() and process.poll() is None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
