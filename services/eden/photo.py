"""A persistent geometry renderer which consumes an immutable CityNav snapshot."""
import asyncio
from collections import deque
from contextlib import nullcontext
import json
from importlib.util import find_spec
import math
import os
from pathlib import Path
import shutil
import signal
import tempfile
import time
import uuid

from aiohttp import web
from services.eden.photo_packet import MEDIA_TYPE, pack_frame


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


class PhotoRenderer:
    def __init__(self, command, scene, style, gpu, generative=None, *, backend="cycles", catalog=None):
        self.command = tuple(map(str, command))
        self.env = {**os.environ, "CUDA_VISIBLE_DEVICES": gpu}
        self.scene = json.loads(scene.read_text()) if scene else {}
        self.style = json.loads(style.read_text())
        self.backend = backend
        self.stream_png = backend != "cycles"
        self.timeout = {"cycles": 120, "rtx": 300, "unreal": 900,"carla":900}[backend]
        self.catalog = catalog
        self.presentation_looks = ()
        self.default_presentation = None
        if catalog and backend in ('unreal', 'carla') and shutil.which('c++') and find_spec('cv2'):
            from tools.visual.city_skies import SKY_HDRIS
            skies = Path(style).parent / 'street-kit/skies'
            looks = catalog.get('presentationLooks', catalog['looks'])
            if all(name in SKY_HDRIS and (skies / SKY_HDRIS[name]).is_file() for name in looks):
                self.presentation_looks = looks
        if backend in ('unreal', 'carla'):
            default = 'cinematic' if self.presentation_looks else 'standard'
            self.default_presentation = os.environ.get('CITYNAV_PRESENTATION', default)
            if self.default_presentation not in ('standard', 'cinematic'):
                raise ValueError('CITYNAV_PRESENTATION must be standard or cinematic')
            if self.default_presentation == 'cinematic' and not self.presentation_looks:
                raise RuntimeError(f'{backend} cinematic lighting requires the street-kit skies, c++ and cv2')
        self.actor_keys = frozenset(catalog["actorKeys"] if catalog else self.scene.get("actors", ()))
        self.weather = self.style.get("weather", "day")
        self.instances = {actor["id"]: actor["mesh"] for actor in self.scene.get("instances", [])}
        self.generative = generative
        self.process = None
        self.worker_dir = None
        self.lock = asyncio.Lock()
        self.recent_log = deque(maxlen=10)
        self.native_sensors = {}

    def profiles(self):
        context = {"width": self.style["width"], "height": self.style["height"]}
        if self.catalog:
            context |= {key: self.catalog[key] for key in ("scenes", "domains", "looks")}
            context["interactive"] = True
        else:
            context.update(scene=self.scene["scene"], weather=self.weather)
        if self.stream_png and not self.catalog:
            context |= {"episode": self.scene["episode"], "seed": self.scene["seed"], "interactive": True}
        options = {
            "rtx": [("city-rtx", "Omniverse RTX · 交互光追"), ("city-path", "Omniverse RTX · 路径追踪")],
            "unreal": [("city-ue", "Unreal Engine 5 · Lumen")],
            "carla": [("city-native", "UE5 · 原生城市街景")],
            "cycles": [("cycles", "Blender Cycles")],
        }
        methods = [{"id": method, "label": label, "timeout": self.timeout, "available": True}
                   for method, label in options[self.backend]]
        if self.backend in ("unreal","carla"):
            methods[0].update(formats=["png", "jpeg"], continuous=True, targetFps=30,
                              defaultPresentation=self.default_presentation)
            if self.presentation_looks:
                methods[0]["presentationLooks"] = self.presentation_looks
        if self.generative:
            methods.extend(self.generative.profiles())
        return [{**method, **context} for method in methods]

    def valid_context(self, state):
        if self.catalog:
            look = state.get("look")
            cinematic = state.get("presentation", self.default_presentation) == "cinematic"
            looks = self.presentation_looks if cinematic else self.catalog["looks"]
            return (
                isinstance(state["scene"], str) and self.catalog["episodes"].get(state["episodeId"]) == state["scene"]
                and type(state["seed"]) is int and 0 <= state["seed"] <= 0xFFFFFFFF
                and state["domain"] in self.catalog["domains"]
                and (look is None or look in looks)
                and (state.get("episodeLook") is None or state["episodeLook"] in looks)
                and len(state["signals"]) <= 256 and all(type(v) is bool for v in state["signals"].values())
            )
        return (
            state["scene"] == self.scene["scene"] and state["weather"] == self.weather
            and (not self.stream_png or (state["episodeId"], state["seed"]) == (self.scene["episode"], self.scene["seed"]))
            and all(type(state["signals"][p["crossing"]]) is bool for p in self.scene["posts"])
        )

    def valid(self, state):
        try:
            if "presentation" in state:
                if self.default_presentation is None or state["presentation"] not in ("standard", "cinematic"):
                    return False
                if state["presentation"] == "cinematic" and not self.presentation_looks:
                    return False
            camera = state["camera"]
            eye, target = camera["eye"], camera["target"]
            return (
                self.valid_context(state)
                and state.get("imageFormat", "png") in (("png", "jpeg") if self.backend in ("unreal","carla") else ("png",))
                and type(state.get("nativeSensors",False)) is bool
                and ("renderTime" not in state or finite(state["renderTime"])
                     and 0 <= state["renderTime"] <= state["tick"]*.05+1e-6)
                and type(state["tick"]) is int and state["tick"] >= 0
                and len(eye) == len(target) == 3 and all(finite(v) for v in [*eye, *target]) and eye != target
                and finite(camera["fov"]) and 20 <= camera["fov"] <= 150
                and finite(camera["far"]) and 1 < camera["far"] <= 300
                and len(state["actors"]) <= 500 and len({a["id"] for a in state["actors"]}) == len(state["actors"])
                and all(isinstance(a["id"], str) and 0 < len(a["id"]) <= 100 and a["mesh"] in self.actor_keys
                        and (not self.stream_png or self.catalog or self.instances.get(a["id"]) == a["mesh"])
                        and all(finite(a[key]) for key in ("x", "y", "z", "yaw"))
                        and ((type(a["stride"]) is int and -2 <= a["stride"] <= 2) if a["mesh"].startswith("pedestrian:")
                             else "stride" not in a)
                        and (not self.stream_png or not a["mesh"].startswith("pedestrian:") or
                             type(a["walkPose"]) is int and 0 <= a["walkPose"] <= 8)
                        and (a.get("walkPhase") is None or finite(a["walkPhase"]) and 0 <= a["walkPhase"] < 1)
                        and ("cyclePhase" not in a or a["mesh"].startswith("bike:") and
                             finite(a["cyclePhase"]) and 0 <= a["cyclePhase"] < 1)
                        for a in state["actors"])
            )
        except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
            return False

    async def read_reply(self):
        while line := await self.process.stdout.readline():
            if line.startswith(b"CITYNAV "):
                return json.loads(line[8:])
            self.recent_log.append(line.decode(errors="replace").strip())
        raise RuntimeError("Renderer exited: " + " ".join(self.recent_log))

    async def start(self):
        if self.process is None:
            self.recent_log.clear()
            env = self.env
            if self.catalog:
                self.worker_dir = tempfile.TemporaryDirectory(prefix=f"citynav-{self.backend}-", dir=self.env["TMPDIR"])
                env = {**env, "CITYNAV_STAGE_DIR": self.worker_dir.name}
            self.process = await asyncio.create_subprocess_exec(
                *self.command, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=None if self.stream_png else asyncio.subprocess.STDOUT,
                start_new_session=self.backend in ("unreal","carla"),limit=4*1024*1024,
            )
            if not (await self.read_reply()).get("ready"):
                raise RuntimeError("Renderer did not initialize")

    async def stop(self):
        if self.process is not None:
            if self.process.returncode is None:
                if self.backend in ("unreal","carla"):
                    self.process.stdin.close()
                    try:
                        await asyncio.wait_for(self.process.wait(), 8)
                    except TimeoutError:
                        try:
                            os.killpg(self.process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                else:
                    try:
                        self.process.kill()
                    except ProcessLookupError:
                        pass
            await self.process.wait()
            self.process = None
        if self.worker_dir:
            self.worker_dir.cleanup()
            self.worker_dir = None
        self.native_sensors.clear()

    async def frame(self, req, state, method):
        try:
            key = state["key"]
            stream = state.get("stream", key)
            if str(uuid.UUID(key)) != key or str(uuid.UUID(stream)) != stream or not self.valid(state):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise web.HTTPBadRequest(reason="invalid or unsupported CityNav render state")
        # Apply the same lighting to direct evaluation, Studio and RGB-only clients.
        if self.default_presentation is not None and "presentation" not in state:
            state = {**state, "presentation": self.default_presentation}
        enhanced = not self.stream_png and method != "cycles"
        if enhanced and not self.generative.available(method):
            raise web.HTTPServiceUnavailable(reason="local renderer weights or runtime are missing")
        queued_at = time.perf_counter()
        packet_requested = self.stream_png and req.headers.get("Accept") == MEDIA_TYPE and bool(state.get("nativeSensors"))
        depth = b""
        async with self.lock:
            queue_ms = (time.perf_counter() - queued_at) * 1000
            with (nullcontext() if self.stream_png else tempfile.TemporaryDirectory(prefix="citynav-photo-")) as directory:
                target = Path(directory) / "frame.png" if directory else None
                try:
                    async with asyncio.timeout(self.timeout):
                        await self.start()
                        job = {"state": {**state, "stream": stream, "packetSensors": packet_requested},
                               "id": key, "method": method}
                        if self.backend == 'carla':
                            job['state']['nativeMap'] = self.catalog['nativeMaps'][state['scene']]
                        if target is not None:
                            job.update(output=str(target), controls=enhanced)
                        self.process.stdin.write((json.dumps(job, allow_nan=False) + "\n").encode())
                        await self.process.stdin.drain()
                        result = await self.read_reply()
                        if result.get("id") != key or "error" in result:
                            raise RuntimeError(result.get("error", "unexpected renderer response"))
                        if result.get("invalid"):
                            raise web.HTTPBadRequest(reason="CityNav actor or signal does not match the selected episode")
                        if self.stream_png:
                            length = result.get("bytes")
                            if type(length) is not int or not 0 < length <= 32 * 1024 * 1024:
                                raise RuntimeError("invalid PNG size from renderer")
                            data = await self.process.stdout.readexactly(length)
                            depth_size = result.get("nativeDepthBytes", 0)
                            if type(depth_size) is not int or not 0 <= depth_size <= 16 * 1024 * 1024:
                                raise RuntimeError("invalid depth buffer size from renderer")
                            if depth_size:
                                depth = await self.process.stdout.readexactly(depth_size)
                        else:
                            data = target.read_bytes()
                except (OSError, RuntimeError, TimeoutError, asyncio.IncompleteReadError, asyncio.CancelledError) as error:
                    await self.stop()
                    if isinstance(error, asyncio.CancelledError):
                        raise
                    req.app.logger.error("%s renderer failed: %s", method, error)
                    raise web.HTTPServiceUnavailable(reason="scene renderer failed")
                if enhanced:
                    try:
                        controls = next(Path(directory).glob("controls-*.exr"), None)
                        if controls is None:
                            raise RuntimeError("Cycles did not produce control passes")
                        data, ms = await self.generative.render(method, state, target, controls,
                                                                 Path(directory) / "generated.png")
                        result["ms"] += ms
                    except (OSError, RuntimeError, TimeoutError, asyncio.CancelledError) as error:
                        await self.generative.stop()
                        if isinstance(error, asyncio.CancelledError):
                            raise
                        req.app.logger.error("%s renderer failed: %s", method, error)
                        raise web.HTTPServiceUnavailable(reason=f"{method} renderer failed")
        content_type = result.get("contentType", "image/png")
        if self.default_presentation and state.get("nativeSensors") and (
                not result.get("nativeSensors") or packet_requested != bool(depth)):
            raise web.HTTPServiceUnavailable(reason="missing native sensor data or incorrect encoding")
        if native := result.get("nativeSensors"):
            if native.get("sampleTick") != state["tick"]:
                raise web.HTTPServiceUnavailable(reason="native sensor tick mismatch")
            if self.backend == "carla":
                scan = native.get("lidar") or {}
                if scan.get("sampleTick") != state["tick"] or scan.get("frame") != native.get("frame"):
                    raise web.HTTPServiceUnavailable(reason="native lidar frame mismatch")
            if depth:
                if len(depth) != native["width"] * native["height"] * 4:
                    raise web.HTTPServiceUnavailable(reason="native depth size mismatch")
                data = pack_frame(data, content_type, native, depth)
                content_type = MEDIA_TYPE
            else:
                self.native_sensors[key] = native
                while len(self.native_sensors)>32:self.native_sensors.pop(next(iter(self.native_sensors)))
        headers = {
            **({"X-CityNav-Native-Sensors":"1"} if result.get("nativeSensors") else {}),
            "X-CityNav-Frame": key, "X-CityNav-Tick": str(state["tick"]),
            "X-CityNav-Method": method, "X-CityNav-Render-Ms": f'{result["ms"]:.1f}',
            **({"X-CityNav-Presentation": state["presentation"]} if self.default_presentation else {}),
        }
        if "timings" in result:
            timings = {**result["timings"], "queue": round(queue_ms, 2)}
            headers["Server-Timing"] = ", ".join(f"{name};dur={ms}" for name, ms in timings.items())
        return web.Response(body=data, content_type=content_type, headers=headers)
