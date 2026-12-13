"""CityNav and its optional local EdenLive WebRTC service."""
import argparse
import asyncio
from hashlib import sha256
import hmac
import json
import logging
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
from urllib.parse import urlencode
import uuid

from aiohttp import web
from aiohttp import WSMsgType
from aiortc import RTCSessionDescription
from PIL import Image
import numpy as np

from .appearance import Appearance
from .generative import GenerativeRenderer
from .photo import PhotoRenderer
from .session import Session, log
from .worker import GpuWorker, PassthroughWorker, reset
from .world import ReferenceWorld

REPO = Path(__file__).resolve().parents[2]
PROFILES = Path(__file__).resolve().with_name("profiles")
EPISODE = re.compile(r"[a-z0-9-]{1,60}")


def load_profile(name):
    path = PROFILES / (name + ".json")
    profile = json.loads(path.read_text())
    width, height, fps = (profile[k] for k in ("width", "height", "fps"))
    if width < 320 or width > 1280 or height > 704 or height < 160 or not 1 <= fps <= 30:
        raise ValueError("Invalid media geometry")
    if width % 32 or height % 32:
        raise ValueError("Both dimensions must be divisible by 32")
    if profile.get("latentChunk", 3) not in (1, 2, 3):
        raise ValueError("Invalid latent chunk length")
    return profile


class Service:
    def __init__(self, args):
        self.args = args
        self.profile = load_profile(args.profile)
        if bitrate := self.profile.get("bitrate"):
            from aiortc.codecs import h264, vpx

            for encoder in (h264, vpx):
                encoder.DEFAULT_BITRATE = bitrate
                encoder.MIN_BITRATE = bitrate * 3 // 4
                encoder.MAX_BITRATE = bitrate * 2
        self.appearance = Appearance.load(args.style)
        self.token = os.getenv("CITYNAV_EDEN_TOKEN")
        self.ice_servers = json.loads(os.getenv("CITYNAV_ICE_SERVERS", "[]"))
        self.sessions = {}
        self.tasks = set()
        self.world = None
        self.shutting_down = False
        if self.profile["backend"] in ("edenlive", "regen"):
            if not args.source or not args.weights or not args.gpu:
                raise ValueError(f"{self.profile['backend']} requires --source, --weights and at least one --gpu")
            if len(set(args.gpu)) != len(args.gpu):
                raise ValueError("GPU UUIDs must be distinct")
            self.workers = [GpuWorker(gpu, self.profile, args.source, args.weights) for gpu in args.gpu]
        else:
            self.workers = [PassthroughWorker(i) for i in range(args.capacity)]
        self.regen_workers = []
        if args.regen_gpu and self.profile["backend"] != "regen":
            runtime = Path(os.environ.get("CITYNAV_EDEN_ROOT", REPO / ".eden")) / "world/alternatives"
            self.regen_profile = load_profile("regen")
            self.regen_workers = [GpuWorker(args.regen_gpu, self.regen_profile, runtime / "regen-native",
                                            runtime / "models/regen/flux.pth")]

    def renderer(self, name=None):
        if name is None:
            return self.profile, self.workers
        if name == "regen" and self.regen_workers:
            return self.regen_profile, self.regen_workers
        raise web.HTTPNotFound(reason="renderer unavailable")

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def start(self, app):
        for worker in self.workers + self.regen_workers:
            if isinstance(worker, GpuWorker):
                self.spawn(self.warm(worker))

    async def warm(self, worker):
        try:
            info = await worker.start()
            log("worker-ready", gpu=worker.gpu, **info)
        except Exception:
            logging.getLogger("citynav.eden").exception("Warmup failed on %s", worker.gpu)

    async def release(self, session, broken):
        worker = session.worker
        if not self.shutting_down and isinstance(worker, GpuWorker):
            try:
                if not broken:
                    await worker.run(reset)
            except Exception:
                broken = True
            if broken:
                worker.shutdown()
                self.spawn(self.warm(worker))
        self.sessions.pop(session.key, None)
        worker.in_use = False

    async def cleanup(self, app):
        self.shutting_down = True
        await asyncio.gather(*(s.close("service-shutdown") for s in list(self.sessions.values())))
        for task in self.tasks.copy():
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for worker in self.workers + self.regen_workers:
            if isinstance(worker, GpuWorker):
                worker.shutdown()

    @web.middleware
    async def guard(self, req, handler):
        if not req.path.startswith("/eden/"):
            return await handler(req)
        origin = req.headers.get("Origin")
        # Browsers may omit Origin on same-origin GETs.
        local_origins = {f"{s}://{req.host}" for s in ("http", "https")}
        if origin and origin not in local_origins and origin not in self.args.allow_origin:
            return web.json_response({"error": "origin"}, status=403)
        headers = {
            "Cache-Control": "no-store", "Vary": "Origin",
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Expose-Headers": (
                "X-CityNav-Frame, X-CityNav-Tick, X-CityNav-Render-Ms, X-CityNav-Method, "
                "X-CityNav-Session, X-CityNav-Reference, X-CityNav-Native-Sensors, "
                "X-CityNav-Presentation, Server-Timing"
            ),
        }
        if origin:
            headers["Access-Control-Allow-Origin"] = origin
        if req.method == "OPTIONS":
            return web.Response(status=204, headers=headers)
        if self.token and not hmac.compare_digest(req.headers.get("Authorization", ""), "Bearer " + self.token):
            return web.json_response({"error": "authorization"}, status=401, headers=headers)
        try:
            response = await handler(req)
        except web.HTTPException as error:
            return web.json_response({"error": error.reason}, status=error.status, headers=headers)
        response.headers.update(headers)
        return response

    async def config(self, req):
        profile, _ = self.renderer(req.query.get("renderer"))
        keys = ("backend", "width", "height", "fps", "warmMs", "stallMs", "maxAgeMs", "tier")
        config = {key: profile[key] for key in keys}
        if bitrate := profile.get("bitrate"):
            config["bitrate"] = bitrate
        if profile.get("direct") and (profile["backend"] == "regen" or self.world and self.world.stream):
            config["direct"] = True
        return web.json_response(config | {"photo": any((self.args.photo_scene, self.args.photo_rtx,
                                                         self.args.photo_rtx_catalog, self.args.photo_unreal))})

    async def health(self, req):
        profile, workers = self.renderer(req.query.get("renderer"))
        return web.json_response({"profile": profile, "workers": [
            {"gpu": worker.gpu, "ready": worker.ready, "busy": worker.in_use, "info": worker.info}
            for worker in workers]})

    def reference_for(self, context):
        if not self.args.references or context["cameraMode"] == "sensor":
            return None
        name = "{episodeId}-{seed}-{cameraMode}-{weather}.png".format(**context)
        path = self.args.references / name
        manifest = path.with_suffix(".json")
        if path.is_file() and manifest.is_file():
            metadata = json.loads(manifest.read_text())
            width, height = self.profile["width"], self.profile["height"]
            with Image.open(path) as image:
                if (image.width, image.height) != (width, height):
                    raise ValueError(f"Reference {name} must be {width}×{height}")
                return np.array(image.convert("RGB")), metadata["camera"], 0

    async def offer(self, req):
        try:
            data = await req.json()
            key, epoch, context = data["sessionId"], data["epoch"], data["context"]
            if (str(uuid.UUID(key)) != key or type(epoch) is not int or epoch < 1
                    or data["type"] != "offer" or not isinstance(data["sdp"], str)
                    or not EPISODE.fullmatch(context["episodeId"])
                    or context["cameraMode"] not in ("robot", "chase", "sensor")
                    or context.get("robotId") not in (None, "go2", "b2", "g1")
                    or type(context["seed"]) is not int or not 0 <= context["seed"] <= 0xFFFFFFFF
                    or context["weather"] not in ("day", "wet", "rain", "night", "snow", "fog")):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise web.HTTPBadRequest(reason="invalid offer")
        profile, workers = self.renderer(context.get("renderer"))
        context = {name: context.get(name) for name in ("episodeId", "cameraMode", "seed", "weather", "robotId")}
        reference = None
        if (name := data["context"].get("referenceId")) is not None:
            if profile["backend"] != "edenlive" or self.world is None or not self.world.stream:
                raise web.HTTPServiceUnavailable(reason="reference streaming unavailable")
            reference = self.world.streaming_session(name, context)
        worker = next((w for w in workers if w.ready and not w.in_use), None)
        if worker is None or self.shutting_down:
            raise web.HTTPServiceUnavailable(reason="no available worker")
        if key in self.sessions:
            raise web.HTTPConflict(reason="duplicate session")
        worker.in_use = True
        session = None
        try:
            appearance = self.appearance.for_context(context)
            references = []
            if reference is None and profile["backend"] == "edenlive" and context["cameraMode"] != "sensor":
                references.extend(appearance.references_for(context, profile["width"], profile["height"]))
                if not references and (preset := self.reference_for(context)) is not None:
                    references.append(preset)
            session = Session(key, epoch, context, worker, profile, self.release,
                              references, self.ice_servers, appearance, reference=reference)
            self.sessions[key] = session
            await session.peer.setRemoteDescription(RTCSessionDescription(data["sdp"], "offer"))
            session.peer.addTrack(session.track)
            await asyncio.wait_for(session.peer.setLocalDescription(await session.peer.createAnswer()), timeout=4)
            session.start()
            answer = session.peer.localDescription
            return web.json_response({"type": answer.type, "sdp": answer.sdp})
        except BaseException:
            if session is not None:
                await session.close("offer-error")
            else:
                worker.in_use = False
            raise

    async def close(self, req):
        try:
            key = (await req.json())["sessionId"]
            if str(uuid.UUID(key)) != key:
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise web.HTTPBadRequest(reason="invalid session ID")
        session = self.sessions.get(key)
        if session is not None:
            self.spawn(session.close("client-close"))
        return web.json_response({"closed": session is not None})

    async def live(self, req):
        selector = req.query.get("renderer")
        profile, workers = self.renderer(selector)
        regen = profile["backend"] == "regen"
        if not profile.get("direct") or not (regen or self.world and self.world.stream):
            raise web.HTTPNotFound()
        socket = web.WebSocketResponse(heartbeat=10, max_msg_size=1_000_000, compress=False)
        await socket.prepare(req)
        session = None
        try:
            data = await socket.receive_json(timeout=5)
            key, epoch, raw = data["sessionId"], data["epoch"], data["context"]
            if (str(uuid.UUID(key)) != key or key in self.sessions or type(epoch) is not int or epoch < 1
                    or raw.get("renderer") != selector):
                raise ValueError("invalid live session")
            context = {name: raw[name] for name in ("episodeId", "cameraMode", "seed", "weather", "robotId")}
            if regen and (not EPISODE.fullmatch(context["episodeId"]) or context["cameraMode"] not in ("robot", "chase")
                          or context["robotId"] not in ("go2", "b2", "g1") or type(context["seed"]) is not int
                          or not 0 <= context["seed"] <= 0xFFFFFFFF
                          or context["weather"] not in ("day", "wet", "rain", "night", "snow", "fog")):
                raise ValueError("invalid CityNav context")
            reference = None if regen else self.world.streaming_session(raw["referenceId"], context)
            worker = next((item for item in workers if item.ready and not item.in_use), None)
            if worker is None or self.shutting_down:
                await socket.close(code=1013, message=b"no available worker")
                return socket
            session = Session(key, epoch, context, worker, profile, self.release, (), (),
                              self.appearance.for_context(context), reference=reference, socket=socket)
            worker.in_use = True
            self.sessions[key] = session
            await socket.send_json({"type": "ready", "sessionId": key, "epoch": epoch})
            session.start()
            async for item in socket:
                if item.type == WSMsgType.BINARY:
                    await session.socket_input(item.data)
        except (KeyError, TypeError, ValueError, TimeoutError, web.HTTPException):
            await socket.close(code=1008, message=b"invalid live session")
        finally:
            if session is not None:
                await session.close("socket-ended")
        return socket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--profile", choices=[p.stem for p in sorted(PROFILES.glob("*.json"))], default="passthrough")
    parser.add_argument("--capacity", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--initial-episode")
    parser.add_argument("--initial-renderer", choices=("original", "city-ue", "city-rtx", "city-path","city-native"))
    parser.add_argument("--gpu", action="append", default=[])
    parser.add_argument("--regen-gpu")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--references", type=Path)
    parser.add_argument("--style", type=Path, help="Appearance JSON with paths relative to that file")
    parser.add_argument("--photo-blender", type=Path)
    parser.add_argument("--photo-scene", type=Path)
    parser.add_argument("--photo-style", type=Path)
    parser.add_argument("--photo-gpu", default="0")
    parser.add_argument("--photo-compute", choices=("OPTIX", "CUDA", "CPU"), default="OPTIX")
    parser.add_argument("--photo-generative", type=Path)
    parser.add_argument("--photo-rtx", type=Path, help="Prepared CityNav OpenUSD scene directory")
    parser.add_argument("--photo-rtx-catalog", type=Path, help="CityNav OpenUSD catalog runtime directory")
    parser.add_argument("--photo-unreal", type=Path, help="Installed Unreal Engine root")
    parser.add_argument("--photo-native-city",type=Path,help="Prepared CARLA native city runtime")
    parser.add_argument("--photo-model-gpu", default="0")
    parser.add_argument("--public-models", type=Path)
    parser.add_argument("--reference-world", action="store_true")
    parser.add_argument("--reference-editor-gpu", default="0")
    parser.add_argument("--reference-render-gpu", default="1")
    parser.add_argument("--allow-origin", action="append", default=[])
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("aioice").setLevel(logging.WARNING)
    service = Service(args)
    app = web.Application(middlewares=[service.guard], client_max_size=64_000)
    app.on_startup.append(service.start)
    app.on_cleanup.append(service.cleanup)
    launch = {"eden": "/eden", "view": "robot"}
    if args.initial_episode:
        launch["episode"] = args.initial_episode
    if args.initial_renderer:
        launch["renderer"] = args.initial_renderer
    async def launch_city(req):
        allowed = ("edenCompare", "edenDiagnostics", "view", "episode", "renderer", "renderBench",
                   "look", "presentation")
        selected = {key: req.query[key] for key in allowed if key in req.query}
        return web.HTTPFound("/src/?" + urlencode(launch | selected))

    async def source_page(_):
        source = REPO / "src"
        modules = sorted(source.glob("*.mjs"))
        digest = sha256()
        for module in modules:
            digest.update(module.name.encode() + b"\0")
            digest.update(module.read_bytes())
        revision = digest.hexdigest()[:16]
        # Version the dependency URLs too. Versioning only app.mjs can still
        # load an older cached module that no longer has the required exports.
        imports = {f"./{module.name}": f"./{module.name}?v={revision}" for module in modules}
        template = (source / "index.html").read_text(encoding="utf-8")
        html = template.replace(
            "<!-- MODULE_IMPORT_MAP -->",
            '<script type="importmap">' + json.dumps({"imports": imports}) + "</script>",
            1,
        )
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    app.router.add_get("/", launch_city)
    app.router.add_get("/src/", source_page)
    app.router.add_get("/src/index.html", source_page)
    app.router.add_get("/style.css", lambda req: web.FileResponse(REPO / "style.css"))
    app.router.add_static("/src/", REPO / "src")
    app.router.add_static("/assets/", REPO / "assets")
    app.router.add_get("/eden/config", service.config)
    app.router.add_get("/eden/health", service.health)
    app.router.add_post("/eden/offer", service.offer)
    app.router.add_post("/eden/close", service.close)
    app.router.add_get("/eden/live", service.live)
    if args.reference_world:
        runtime = Path(os.environ.get("CITYNAV_EDEN_ROOT", REPO / ".eden"))
        public = args.public_models or runtime / "models/visual"
        world = service.world = ReferenceWorld(REPO, runtime, public, args.reference_editor_gpu,
                                                args.reference_render_gpu,
                                                stream=service.profile["backend"] == "edenlive",
                                                regen=bool(service.regen_workers))
        app.router.add_get("/eden/world/config", world.config)
        app.router.add_post("/eden/world/start", world.start)
        app.router.add_post("/eden/world/frame", world.frame)
        app.router.add_route("OPTIONS", "/eden/world/{path}", service.config)
        app.on_cleanup.append(world.cleanup)
    photo_paths = (args.photo_blender, args.photo_scene, args.photo_style)
    photos = []
    if any(photo_paths):
        if not all(path is not None and path.is_file() for path in photo_paths):
            parser.error("Photo requires Blender, a CityNav scene manifest and a style JSON")
        blender, scene, style = (path.resolve() for path in photo_paths)
        generative = None
        if args.photo_generative:
            root = Path(os.environ.get("CITYNAV_EDEN_ROOT", REPO / ".eden"))
            public = args.public_models or root / "models/visual"
            generative = GenerativeRenderer(REPO, root, public, args.photo_generative, args.photo_model_gpu)
        command = (blender, "--background", "--factory-startup", "--threads", "4", "--python-exit-code", "1",
                   "--python", REPO / "tools/visual/cycles-worker.py", "--", scene, style, args.photo_compute)
        photos.append(PhotoRenderer(command, scene, style, args.photo_gpu, generative))
    eden_root = Path(os.environ.get("CITYNAV_EDEN_ROOT", REPO / ".eden"))
    junction = eden_root / "junction"
    catalog = None
    if args.photo_rtx_catalog or args.photo_unreal or args.photo_native_city:
        catalog = json.loads(subprocess.check_output(
            ["node", REPO / "tools/visual/export-scene.mjs", "--catalog"], cwd=REPO, text=True))
        complete_catalog=catalog
        catalog={**catalog,"scenes":[s for s in catalog["scenes"] if not s.startswith("native-")],
                 "episodes":{k:v for k,v in catalog["episodes"].items() if not v.startswith("native-")}}
    if args.photo_rtx or args.photo_rtx_catalog:
        if args.photo_rtx and args.photo_rtx_catalog:
            parser.error("Select a prepared RTX scene or the RTX catalog")
        worker = (sys.executable, REPO / "tools/visual/rtx-worker.py")
        if args.photo_rtx_catalog:
            runtime = args.photo_rtx_catalog.resolve()
            if not runtime.is_dir():
                parser.error("Missing RTX catalog runtime directory")
            photo = PhotoRenderer((*worker, "--catalog", runtime), None, REPO / "assets/visual/rain-junction.json",
                                  args.photo_gpu, backend="rtx", catalog=catalog)
        else:
            root = args.photo_rtx.resolve()
            scene, style, stage = (root / name for name in ("scene.json", "style.json", "junction.usdc"))
            if not all(path.is_file() for path in (scene, style, stage)):
                parser.error("RTX renderer needs scene.json, style.json and junction.usdc")
            photo = PhotoRenderer((*worker, stage), scene, style, args.photo_gpu, backend="rtx")
        photo.env["PYTHONPATH"] = os.pathsep.join((str(junction / "python"), str(junction / "usd"),
                                                  photo.env.get("PYTHONPATH", "")))
        xdg = junction / "runtime"
        xdg.mkdir(parents=True, exist_ok=True, mode=0o700)
        photo.env["XDG_RUNTIME_DIR"] = str(xdg)
        temp = junction.parent / "tmp"
        temp.mkdir(parents=True, exist_ok=True)
        photo.env.setdefault("TMPDIR", str(temp))
        photo.env.setdefault("XDG_CACHE_HOME", str(junction.parent / "cache"))
        photos.append(photo)
    if args.photo_unreal:
        editor = args.photo_unreal.resolve() / "Engine/Binaries/Linux/UnrealEditor"
        runtime = eden_root / "unreal"
        module = runtime / "project/Binaries/Linux/libUnrealEditor-CityNavUE.so"
        if not os.access(editor, os.X_OK) or not module.is_file():
            parser.error("Build the project-local Unreal bridge with tools/visual/prepare-ue.sh")
        cli = (sys.executable, REPO / "tools/visual/unreal-worker.py", editor, runtime, junction)
        photo = PhotoRenderer(cli, None, REPO / "assets/visual/rain-junction.json", args.photo_gpu,
                              backend="unreal", catalog=catalog)
        photo.env["PYTHONPATH"] = os.pathsep.join((str(junction / "usd"), photo.env.get("PYTHONPATH", "")))
        temp = eden_root / "tmp"
        temp.mkdir(parents=True, exist_ok=True)
        photo.env.setdefault("TMPDIR", str(temp))
        photos.insert(0, photo)
    if args.photo_native_city:
        native_root=args.photo_native_city.resolve()
        if not (native_root/"map.json").is_file():parser.error("Prepare the native map with tools/visual/prepare-native-city.sh")
        has_additional_maps=any(native_root.glob("release/*/CarlaUnreal/Packs/AdditionalMaps/carla-pack.json"))
        native_maps={scene:town for scene,town in complete_catalog['nativeMaps'].items()
            if (Path(town).name=='Town10HD_Opt' or (native_root/'maps'/f'{Path(town).name}.json').is_file())
            and (Path(town).name!='Town_C' or has_additional_maps)}
        native_catalog={**complete_catalog,"scenes":list(native_maps),"nativeMaps":native_maps,
            "episodes":{k:v for k,v in complete_catalog["episodes"].items() if v in native_maps},
            "domains":[d for d in complete_catalog["domains"] if d!='blizzard'],
            "presentationLooks":complete_catalog["looks"],
            "looks":[look for look in complete_catalog["looks"] if look!='light-snow']}
        cli=(sys.executable,REPO/"tools/visual/native-city-worker.py",native_root)
        photo=PhotoRenderer(cli,None,REPO/"assets/visual/rain-junction.json",args.photo_gpu,
            backend="carla",catalog=native_catalog)
        photos.insert(0,photo)
    if photos:
        methods = {method["id"]: photo for photo in photos for method in photo.profiles()}

        async def photo_config(_):
            first = photos[0]
            return web.json_response({"scene": first.scene.get("scene"), "weather": first.weather,
                                      "width": first.style["width"], "height": first.style["height"],
                                      "backend": first.backend,
                                      "methods": [method for photo in photos for method in photo.profiles()]})

        async def photo_frame(req):
            try:
                state = await req.json()
                method = state.get("method", "cycles")
                photo = methods[method]
            except (ValueError, AttributeError, KeyError, TypeError):
                raise web.HTTPBadRequest(reason="invalid or unsupported CityNav render state")
            return await photo.frame(req, state, method)

        async def stop_photo(_):
            for photo in photos:
                await photo.stop()
                if photo.generative:
                    await photo.generative.stop()

        async def native_sensors(req):
            key=req.match_info["key"]
            for renderer in photos:
                if key in renderer.native_sensors:return web.json_response(renderer.native_sensors[key])
            raise web.HTTPNotFound(reason="native observation expired or unavailable")

        app.router.add_get("/eden/photo/config", photo_config)
        app.router.add_post("/eden/photo/frame", photo_frame)
        app.router.add_get("/eden/photo/sensors/{key}",native_sensors)
        app.on_cleanup.append(stop_photo)
    app.router.add_route("OPTIONS", "/eden/{path}", service.config)
    app.router.add_route("OPTIONS", "/eden/photo/{path}", service.config)
    tls = None
    if args.cert:
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(args.cert, args.key)
    web.run_app(app, host=args.host, port=args.port, ssl_context=tls, access_log=None)


if __name__ == "__main__":
    main()
