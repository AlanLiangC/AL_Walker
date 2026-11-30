"""Render the CityNav camera and actors in a resident Omniverse RTX process."""
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np
import ovrtx
import ovstage
from fast_png import PngEncoder
from rtx_catalog import Catalog
from rtx_weather import Atmosphere, native_haze


stage_tools = runpy.run_path(str(Path(__file__).with_name("rtx-stage.py")))
vector = stage_tools["vector"]
RENDER_PRODUCTS = stage_tools["RENDER_PRODUCTS"]
COLOR_OUTPUT = stage_tools["COLOR_OUTPUT"]
LIVE_DEPTH = stage_tools["LIVE_DEPTH"]
PATH_DEPTH = stage_tools["PATH_DEPTH"]
PATH_DEPTH_RANGE = stage_tools["PATH_DEPTH_RANGE"]
PARKED_Z = stage_tools["PARKED_Z"]


def camera_matrix(camera):
    eye = np.array(vector(camera["eye"]))
    forward = np.array(vector(camera["target"])) - eye
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 0, 1])
    right /= np.linalg.norm(right)
    matrix = np.eye(4)
    matrix[:3, :3] = [right, np.cross(right, forward), -forward]
    matrix[3, :3] = eye
    return matrix


class Scene:
    def __init__(self, target, bundle, style, renderer, encoder, resources, seed, haze):
        self.bundle = bundle
        self.renderer = renderer
        self.encoder = encoder
        self.atmosphere = Atmosphere(style["atmosphere"], seed, haze) if style.get("atmosphere") else None
        self.instances = {row["id"]: row["mesh"] for row in bundle["instances"]}
        self.stage = ovstage.Stage("CityNav")
        resources.callback(self.stage.destroy)
        self.renderer.attach_ovstage(self.stage)
        resources.callback(self.renderer.detach_ovstage)
        self.ordinal = 1
        ovstage.population.open_usd(self.stage, str(target), ordinal=self.ordinal)
        self.stage.advance_write_floor(self.ordinal, ovstage.Scope.ALL).wait()
        paths = resources.enter_context(ovstage.PathDictionary(self.stage))
        transforms = ["/World/Robot"]
        self.actor_nodes = {}
        self.walk_nodes = {}
        for i, actor in enumerate(self.bundle["instances"]):
            name = f"/World/Actors/A{i}"
            self.actor_nodes[actor["id"]] = len(transforms)
            transforms.append(name)
            if actor["mesh"].startswith("pedestrian:"):
                self.walk_nodes[actor["id"]] = len(transforms)
                transforms.extend(f"{name}/P{pose}" for pose in range(25))
        self.signal_nodes = []
        for i, post in enumerate(self.bundle["posts"]):
            self.signal_nodes.append((len(transforms), post["crossing"]))
            transforms.extend([f"/World/Signals/S{i}Red", f"/World/Signals/S{i}Green"])
        self.matrices = np.repeat(np.eye(4)[None], len(transforms), axis=0)
        self.committed = None
        self.changed = np.zeros(((len(transforms) + 63)//64)*64, dtype=np.uint8)
        self.xform = paths.intern_token("omni:xform")
        self.focal_length = paths.intern_token("focalLength")
        self.clipping_range = paths.intern_token("clippingRange")
        self.xform_query = resources.enter_context(self.stage.query_from_path_list(
            paths.create_path_list_from_strings(transforms)))
        self.camera_query = resources.enter_context(self.stage.query_from_path_list(
            paths.create_path_list_from_strings([stage_tools["CAMERA"]])))
        self.last_fov = None
        self.last_far = None
        self.previous = None

    def accepts(self, state):
        return (all(self.instances.get(row["id"]) == row["mesh"] for row in state["actors"])
                and all(crossing in state["signals"] for _, crossing in self.signal_nodes))

    def update(self, state):
        self.ordinal += 1
        camera = state["camera"]
        self.matrices[:] = np.eye(4)
        self.matrices[0] = camera_matrix(camera)
        for matrix_index in self.actor_nodes.values():
            self.matrices[matrix_index, 3, 2] = PARKED_Z
        for row in state["actors"]:
            cos, sin = math.cos(row["yaw"]), math.sin(row["yaw"])
            matrix = self.matrices[self.actor_nodes[row["id"]]]
            matrix[:2, :2] = [[cos, -sin], [sin, cos]]
            matrix[3, :3] = vector((row["x"], row["y"], row["z"]))
            if row["id"] in self.walk_nodes:
                index = self.walk_nodes[row["id"]]
                self.matrices[index:index+25, 3, 2] = PARKED_Z
                phase = row.get("walkPhase")
                pose = 1 + min(23, int(phase * 24)) if phase is not None else (
                    0 if row["walkPose"] == 0 else 1+(row["walkPose"]-1)*3)
                self.matrices[index+pose, 3, 2] = 0
        for index, crossing in self.signal_nodes:
            self.matrices[index+int(not state["signals"][crossing]), 3, 2] = PARKED_Z
        if self.committed is None:
            self.stage.write_attribute(self.xform_query, self.xform, ordinal=self.ordinal,
                                       tensors=self.matrices, is_array=False).wait()
            self.committed = self.matrices.copy()
        else:
            count = len(self.matrices)
            changed = self.changed[:count]
            changed[:] = np.any(self.committed != self.matrices, axis=(1, 2))
            if changed.any():
                mask = np.packbits(self.changed, bitorder="little").view("<u8").tolist()
                self.stage.write_attribute(self.xform_query, self.xform, ordinal=self.ordinal,
                                           tensors=self.matrices, is_array=False, mask=mask, count=count).wait()
                np.copyto(self.committed, self.matrices)
        if camera["fov"] != self.last_fov:
            focal = np.array([18 / math.tan(math.radians(camera["fov"])/2)], dtype=np.float32)
            self.stage.write_attribute(self.camera_query, self.focal_length, ordinal=self.ordinal,
                                       tensors=focal, is_array=False).wait()
            self.last_fov = camera["fov"]
        if camera["far"] != self.last_far:
            clip = np.array([[.055, camera["far"]]], dtype=np.float32)
            self.stage.write_attribute(self.camera_query, self.clipping_range, ordinal=self.ordinal,
                                       tensors=clip, is_array=False).wait()
            self.last_far = camera["far"]
        self.stage.advance_write_floor(self.ordinal, ovstage.Scope.ALL).wait()

    def render(self, job):
        t0 = time.perf_counter()
        state, method = job["state"], job["method"]
        product = RENDER_PRODUCTS[method]
        previous = self.previous
        same_stream = previous and previous[:2] == (method,state["stream"]) and previous[2] <= state["tick"]
        delta = (state["tick"] - previous[2]) * .05 if same_stream else 0
        if not same_stream or method == "city-path":
            self.renderer.reset()
        self.update(state)
        updated = time.perf_counter()
        # Consume all reference samples or return the latest image after a bounded iteration count.
        for _ in range(8 if method == "city-path" else 1):
            products = self.renderer.step(render_products={product}, delta_time=max(.001, delta),
                                          ordinal=self.ordinal)
            frame = products[product].frames[-1]
            if method == "city-rtx" or frame.converged:
                break
            delta = 0
        rendered = time.perf_counter()
        output = frame.render_vars[COLOR_OUTPUT].map(device=ovrtx.Device.CPU)
        try:
            pixels = np.from_dlpack(output)[..., :3].copy()
        finally:
            output.unmap()
        depth = None
        if self.atmosphere:
            depth_key = LIVE_DEPTH if method == "city-rtx" else PATH_DEPTH
            output = frame.render_vars[depth_key].map(device=ovrtx.Device.CPU)
            try:
                depth = np.from_dlpack(output)[..., 0].astype(np.float32, copy=True)
            finally:
                output.unmap()
        mapped = time.perf_counter()
        if depth is not None:
            if method == "city-path":
                depth *= PATH_DEPTH_RANGE
            pixels = self.atmosphere.apply(pixels, depth, self.matrices[0],
                                           state["camera"]["fov"], state["tick"])
        styled = time.perf_counter()
        png = self.encoder.encode(pixels)
        self.previous = method,state["stream"],state["tick"]
        end = time.perf_counter()
        timings = {name: round((b-a)*1000, 2) for name, a, b in (
            ("state", t0, updated), ("gpu", updated, rendered), ("read", rendered, mapped),
            ("weather", mapped, styled), ("png", styled, end)
        )}
        return png, timings


def reply(value):
    sys.stdout.buffer.write(("CITYNAV " + json.dumps(value, separators=(",", ":")) + "\n").encode())


def main():
    with ExitStack() as resources, ExitStack() as active:
        cache = Path(os.environ["XDG_CACHE_HOME"]) / "citynav-rtx"
        cache.mkdir(parents=True, exist_ok=True)
        renderer = ovrtx.Renderer(ovrtx.RendererConfig(cache_root_path=str(cache),
            enable_global_cache_root=False, enable_crash_reporter=False))
        resources.callback(renderer.destroy)
        encoder = PngEncoder()
        resources.callback(encoder.close)
        haze = native_haze(cache)
        catalog = Catalog(Path(sys.argv[2]), stage_tools) if sys.argv[1] == "--catalog" else None
        context = scene = None
        if not catalog:
            target = Path(sys.argv[1])
            bundle = json.loads((target.parent / "scene.json").read_text())
            style = json.loads((target.parent / "style.json").read_text())
            scene = Scene(target, bundle, style, renderer, encoder, active, bundle["seed"], haze)
        reply({"ready": True})
        sys.stdout.buffer.flush()
        for line in sys.stdin:
            job = json.loads(line)
            start = time.perf_counter()
            try:
                state = job["state"]
                if catalog:
                    next_context = (state["scene"], state["episodeId"], state["seed"], state["domain"],
                                    state.get("look"), state.get("episodeLook"))
                    if next_context != context:
                        active.close()
                        root = active.enter_context(TemporaryDirectory(
                            prefix="active-", dir=os.environ["CITYNAV_STAGE_DIR"]))
                        target = Path(root) / "world.usdc"
                        bundle, style = catalog.compose(target, state)
                        scene = Scene(target, bundle, style, renderer, encoder, active, state["seed"], haze)
                        context = next_context
                if not scene.accepts(state):
                    reply({"id": job["id"], "invalid": True})
                    sys.stdout.buffer.flush()
                    continue
                png, timings = scene.render(job)
                elapsed = (time.perf_counter()-start)*1000
                timings["scene"] = round(max(0, elapsed-sum(timings.values())), 2)
                reply({"id": job["id"], "ms": elapsed,
                       "timings": timings, "bytes": len(png)})
                sys.stdout.buffer.write(png)
            except Exception as error:
                reply({"id": job["id"], "error": str(error)})
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
