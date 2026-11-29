"""Render CityNav snapshots in one resident Unreal Editor; PNG sensors or JPEG preview."""
import json
from io import BytesIO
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
from PIL import Image

from fast_png import PngEncoder
from rtx_catalog import Catalog
from unreal_assets import adapt_stage, unpack_asset


WIDTH, HEIGHT = 960, 540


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


def launch(editor, runtime, fd):
    gpu = os.environ.get("CUDA_VISIBLE_DEVICES", "0").split(",")[0]
    env = {**os.environ, "CITYNAV_UE_PIPE": str(fd),
           "XDG_CACHE_HOME": str(runtime / "xdg-cache"), "XDG_CONFIG_HOME": str(runtime / "xdg-config"),
           "XDG_DATA_HOME": str(runtime / "xdg-data"), "XDG_RUNTIME_DIR": str(runtime / "xdg-runtime"),
           "TMPDIR": str(runtime / "tmp"), "UE-LocalDataCachePath": str(runtime / "ddc"),
           "UE-SharedDataCachePath": "None", "__GL_SHADER_DISK_CACHE_PATH": str(runtime / "xdg-cache")}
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
            f"-UserDir={runtime / 'user'}", f"-abslog={runtime / 'user/Saved/Logs/CityNavBridge.log'}"]
    if gpu.isdigit():
        args.append(f"-graphicsadapter={gpu}")
    if os.getuid() == 0:
        args[:0] = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", "--pdeathsig", "TERM", "--"]
    with (runtime / "editor-console.log").open("wb") as log:
        return subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=(fd,))


def reply(meta, image=b""):
    sys.stdout.buffer.write(("CITYNAV " + json.dumps(meta, separators=(",", ":")) + "\n").encode())
    if image:
        sys.stdout.buffer.write(image)
    sys.stdout.buffer.flush()


def capture(connection, stream, message):
    content = json.dumps(message, separators=(",", ":")).encode()
    connection.sendall(struct.pack("<I", len(content)) + content)
    result = receive(stream, 65536)
    if result.get("error") or result.get("invalid"):
        return result, None
    if result["bytes"] != WIDTH * HEIGHT * 4:
        raise RuntimeError("Unreal capture returned an unexpected pixel format")
    raw = stream.read(result["bytes"])
    if len(raw) != result["bytes"]:
        raise RuntimeError("Unreal capture ended before the full frame arrived")
    return result, raw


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
        look = state.get("look")
        if not look:
            look = {"outdoor": "daylight", "ideal": "daylight", "storm-night": "rainy-night"}.get(state["domain"])
        profile = district_looks["looks"].get(look)
        if profile is not None:
            options["districtLook"] = profile
            if profile.get("practicalLumens"):
                options["streetFixtures"] = district_looks["streetFixtures"]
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
    encoder = PngEncoder()
    connection, child = socket.socketpair()
    try:
        with child:
            process = launch(editor, runtime, child.fileno())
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
                    stamp = look_file.stat().st_mtime_ns
                    if stamp != look_stamp:
                        district_looks = json.loads(look_file.read_text())
                        look_stamp = stamp
                    key = (state["scene"], state["episodeId"], state["seed"], state["domain"], state.get("look"), stamp)
                    message = {"state": state}
                    pending = None
                    if key != context:
                        pending = TemporaryDirectory(prefix="stage-", dir=active)
                        stage_dir = Path(pending.name)
                        stage_dir.chmod(0o755)
                        target = stage_dir / "world.usdc"
                        bundle, style = catalog.compose(target, state)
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
                        warm, _ = capture(connection, stream, probe)
                        if warm.get("error") or warm.get("invalid"):
                            pending.cleanup()
                            context = None
                            reply({k: v for k, v in warm.items() if k in ("error", "invalid")} | {"id": job["id"]})
                            continue
                        district_warmed = True
                    result, raw = capture(connection, stream, message)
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
                    if image_format == "jpeg":
                        output = BytesIO()
                        Image.frombytes('RGB',(WIDTH,HEIGHT),raw,'raw','BGRX').save(
                            output, format="JPEG", quality=94, subsampling=0)
                        png = output.getvalue()
                    else:
                        pixels = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 4)[..., 2::-1].copy()
                        png = encoder.encode(pixels)
                    end = time.perf_counter()
                    timings = {"scene": round((composed-start)*1000, 2), "state": round(result["state"], 2),
                               "renderReadback": round(result["renderReadback"], 2), image_format: round((end-mapped)*1000, 2)}
                    reply({"id": job["id"], "ms": (end-start)*1000, "timings": timings, "bytes": len(png),
                           "contentType": "image/jpeg" if image_format == "jpeg" else "image/png"}, png)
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
