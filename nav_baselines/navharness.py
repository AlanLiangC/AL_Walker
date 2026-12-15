"""Run the upstream NavHarness tools with a local VLM and the CityNav simulator."""
from __future__ import annotations

import argparse
import base64
from contextlib import ExitStack
from dataclasses import asdict
from io import BytesIO
import json
import math
import os
from pathlib import Path
import sys
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw
import requests

from nav_baselines.classic import ROOT, command, obstacle_points, route_target
from nav_baselines.navgpt3 import route_instruction
from nav_baselines.runner import record_rgb, write_json
from nav_cap.adapters.citynav_adapter import DEFAULT_SENSOR_SUITE, CityNavPhysicalAdapter
from nav_cap.harness.policy_engine import load_config
from nav_cap.perception.pipeline import PerceptionPipeline


class CameraAdapter(CityNavPhysicalAdapter):
    def _build_bundle(self, result, **kwargs):
        self.snapshot = result["visual"]
        return super()._build_bundle(result, **kwargs)

    def side_view(self, angle):
        state = self.snapshot
        camera = state["camera"]
        x, y, z = camera["eye"]
        dx, dy, dz = np.array(camera["target"]) - camera["eye"]
        sine, cosine = math.sin(angle), math.cos(angle)
        target = [x + dx * cosine - dz * sine, y + dy, z + dx * sine + dz * cosine]
        key = str(uuid4())
        response = self._http.post(
            f"{self.endpoint}/eden/photo/frame",
            json={**state, "camera": {**camera, "target": target}, "key": key, "stream": self._stream,
                  **({"presentation": self.presentation} if self.presentation else {}),
                  "method": self.method, "imageFormat": "jpeg", "nativeSensors": self.method == "city-native"},
            timeout=300,
        )
        response.raise_for_status()
        if response.headers.get("X-CityNav-Frame") != key or response.headers.get("X-CityNav-Tick") != str(state["tick"]):
            raise RuntimeError("Auxiliary camera frame did not match the simulator snapshot")
        return Image.open(BytesIO(response.content)).copy()


def encoded_png(image, *, resize=False):
    if not isinstance(image, Image.Image):
        image = Image.fromarray(image)
    if resize:
        image.thumbnail((512, 512))
    stream = BytesIO()
    image.save(stream, format="PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


class CityNavTools:
    def __init__(self, env, obs, info, trace, append_video, instruction):
        self.env, self.obs, self.info = env, obs, info
        self.trace, self.append_video = trace, append_video
        self.append_video(obs.rgb)
        self.instruction = instruction
        self.done = False
        self.tick_count = 0
        self.markers = {}
        params = load_config()
        params["open_vocab_vision"] = params["rare_vlm"] = {"enabled": False}
        self.perception = PerceptionPipeline(params)
        self.world = self.perception.process(obs)

    def _step(self, move):
        previous_events = len(self.info["events"])
        for _ in range(5):
            if self.done:
                break
            forward = 0.55 if move == 1 else 0.0
            yaw_left = 0.0 if move == 1 else math.pi / 3 * (1 if move == 2 else -1)
            action = command(self.world, forward, yaw_left)
            row = {"tick": self.tick_count, "time_s": self.obs.sim_time, "primitive": move,
                   "action": asdict(action), "remaining_m": self.world.goal.remaining_route_m}
            self.trace.write(json.dumps(row, allow_nan=False) + "\n")
            self.obs, _, term, trunc, self.info = self.env.step(action.throttle, action.turn, action.brake)
            self.done = term or trunc
            self.tick_count += 1
            self.append_video(self.obs.rgb)
            self.world = self.perception.process(self.obs, last_action=action)
        events = self.info["events"][previous_events:]
        return {"truncated": self.done,
                "info": {"collision": any(e["code"].startswith("collision") for e in events),
                         "remaining_m": self.world.goal.remaining_route_m}}

    def _map(self):
        canvas = Image.new("RGB", (320, 320), "#f4f3ef")
        draw = ImageDraw.Draw(canvas)
        center = 160
        scale = 21
        for ahead, left in obstacle_points(self.world, self.obs, depth=False):
            draw.point((center - scale * left, center - scale * ahead), fill="#555555")
        ahead, left = route_target(self.world, lookahead=3.0, max_macro_horizon=10.0)
        x = np.clip(center - scale * left, 4, 315)
        y = np.clip(center - scale * ahead, 4, 315)
        draw.line((center, center, x, y), fill="#2765a7", width=3)
        draw.ellipse((155, 155, 165, 165), fill="#a62d2d")
        track_tag = getattr(self.obs, "eval_track", "track-c")
        draw.text((10, 10), f"Ahead is up ({track_tag}). Blue = macro goal.", fill="#333333")
        out = {"map": encoded_png(canvas), "orientation": "robot heading up", "map_window_m": 320 / scale,
               "eval_track": track_tag, "markers": list(self.markers)}
        if track_tag == "track-b" and getattr(self.obs, "public_map_rgb", None) is not None:
            out["public_bev_map"] = encoded_png(self.obs.public_map_rgb)
        return out

    def call(self, name, inputs=None):
        inputs = inputs or {}
        if name == "reset":
            return {"instruction": self.instruction, "tour_length": 1}
        if name == "observe":
            return {"rgb": encoded_png(self.obs.rgb, resize=True)}
        if name == "step":
            return self._step(inputs["action"])
        if name == "get_map":
            return self._map()
        if name == "look_around":
            return {"views": [encoded_png(self.obs.rgb, resize=True), *[
                encoded_png(self.env.side_view(angle), resize=True) for angle in (math.pi / 2, math.pi, -math.pi / 2)
            ]]}
        if name == "mark":
            label = inputs["label"]
            self.markers[label] = (self.world.ego.x, self.world.ego.z)
            return {"marked": {"label": label}}
        return {"error": f"CityNav does not expose {name}"}


SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {"enum": ["observe", "get_map", "step", "mark", "close_task", "list_files", "read_file", "write_file"]},
        "actions": {"type": "array", "items": {"type": "integer", "enum": [1, 2, 3]}, "maxItems": 3},
        "label": {"type": "string"}, "evidence": {"type": "string"}, "status": {"enum": ["complete", "incomplete"]},
        "path": {"type": "string"}, "text": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["tool"], "additionalProperties": False,
}


def multimodal_reply(value):
    items = value if isinstance(value, list) else [value]
    parts = []
    for item in items:
        if hasattr(item, "data") and isinstance(item.data, bytes):
            image = base64.b64encode(item.data).decode("ascii")
            parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}})
        else:
            parts.append({"type": "text", "text": item if isinstance(item, str) else json.dumps(item)})
    return parts


class ToolDialogue:
    def __init__(self, bridge, url, model):
        self.bridge, self.url, self.model = bridge, url, model
        self.messages = [{"role": "system", "content": (
        "Navigate the CityNav sidewalk. Use one tool per turn via JSON. observe gets a photo, get_map gets "
        "local LiDAR with a blue route cue, step takes actions (1 forward, 2 left 30 degrees, 3 right 30 degrees), "
        "mark records a landmark, close_task sets status and evidence. Collision checks matter. "
        "list_files/read_file inspect the run workspace. write_file records text in run/tasks/0/handover.md. "
        "Use the route cue and follow the sidewalk. Use step to make progress before closing. "
        "For motion, include a nonempty actions array. For example, use "
        '{"tool":"step","actions":[1],"summary":"The route is clear ahead."} to go forward. '
        "Include a short decision summary in the summary field."
        )}]
        self.messages.append({"role": "user", "content": multimodal_reply(bridge.get_goal()) + multimodal_reply(bridge.observe())})
        self.http = requests.Session()
        self.http.trust_env = False

    def close(self):
        self.http.close()

    def turn(self):
        bridge, messages = self.bridge, self.messages
        response = self.http.post(f"{self.url.rstrip('/')}/chat/completions",
                                  json={"model": self.model, "messages": [*messages[:2], *messages[2:][-6:]],
                                        "temperature": 0, "max_tokens": 250, "structured_outputs": {"json": SCHEMA}},
                                  timeout=120)
        response.raise_for_status()
        text = response.json()["choices"][0]["message"]["content"]
        picked = json.loads(text)
        tool = picked["tool"]
        if tool == "step":
            reply = bridge.step(picked.get("actions", []))
        elif tool == "mark":
            reply = bridge.mark(picked.get("label", "landmark"))
        elif tool == "close_task":
            reply = bridge.close_task(picked.get("status", "incomplete"), picked.get("evidence", ""))
        elif tool == "write_file":
            reply = bridge.write_file(picked.get("path", "run/tasks/0/handover.md"), picked.get("text", ""))
        elif tool in {"list_files", "read_file"}:
            reply = {"list_files": bridge.list_files, "read_file": bridge.read_file}[tool](picked.get("path", ""))
        else:
            reply = {"observe": bridge.observe, "get_map": bridge.get_map}[tool]()
        parts = multimodal_reply(reply)
        if tool == "step" and not picked.get("actions"):
            parts.append({"type": "text", "text": "No motion executed. Include actions: [1] for forward, [2] for left, [3] for right."})
        messages.extend([{"role": "assistant", "content": text}, {"role": "user", "content": parts}])
        del messages[2:-6]
        result = {"request": picked, "reply": reply if isinstance(reply, dict) else
                  [part["text"][:1000] for part in parts if part["type"] == "text"]}
        if tool == "get_map":
            image = next((p["image_url"]["url"] for p in parts if p["type"] == "image_url"), None)
            if image:
                result["map_b64"] = image.split(",", 1)[1]
        return result


def run_tools(bridge, scene, url, model, turns):
    dialogue = ToolDialogue(bridge, url, model)
    calls = []
    try:
        for _ in range(turns):
            call = dialogue.turn()
            calls.append({**call, "sim_tick": scene.tick_count})
            if scene.done or call["request"]["tool"] == "close_task" or bridge._state.get("budget_exhausted"):
                break
    finally:
        dialogue.close()
    return calls


def setup_bridge(runtime, output, memory, instruction):
    sys.path[:0] = [str(runtime / "navharness-python"), str(runtime / "src/NavHarness")]
    workspace = output / "workspace"
    os.environ.update(NAVH_STATE_FILE=str(output / "bridge_state.json"), NAVH_LIVE_DIR=str(output / "frames"),
                      NAVH_TOOLSET="all", NAVH_STOP_VIEWS="4", NAVH_STEP_BUDGET="150", NAVH_BENCH="ivln",
                      NAVH_WORKSPACE=str(workspace), NAVH_HOUSE_DIR=str(memory), NAVH_MARK_DIR=str(memory / "markers"))
    from core.harnesses.navh.bridge import bridge

    task_dir = workspace / "run/tasks/0"
    task_dir.mkdir(parents=True)
    (task_dir / "goal.md").write_text(instruction + "\n", encoding="utf-8")
    bridge._state.update(task=0, writable=["run/tasks/0/handover.md"])
    bridge._save()
    return bridge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", default="native-02-e02")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8771")
    parser.add_argument("--vlm-url", default="http://127.0.0.1:8878/v1")
    parser.add_argument("--model", default="gpt-roam-qwen")
    parser.add_argument("--instruction")
    parser.add_argument("--memory-dir", type=Path, help="Optional shared directory for landmark photos")
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.max_turns < 1:
        parser.error("--max-turns must be positive")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    runtime = Path(os.environ.get("CITYNAV_EDEN_ROOT", ROOT / ".eden")) / "baselines"
    memory = args.memory_dir.resolve() if args.memory_dir else output / "memory"

    manifest = json.loads((ROOT / "benchmark/episodes.json").read_text())
    episode = next((row for field in ("episodes", "challenges", "socialEpisodes") for row in manifest[field]
                    if row["id"] == args.episode), None)
    if episode is None:
        parser.error(f"Unknown episode {args.episode}")
    inputs = [dict(s) if s["type"] not in {"imu", "gps"} else {"id": s["id"], "type": s["type"]}
              for s in DEFAULT_SENSOR_SUITE]
    with ExitStack() as stack:
        env = stack.enter_context(CameraAdapter(args.episode, "go2", endpoint=args.endpoint, ticks=2, sensors=inputs))
        obs, info = env.reset(seed=episode["seed"])
        trace = stack.enter_context((output / "trace.jsonl").open("w", encoding="utf-8"))
        append_video = stack.enter_context(record_rgb(output / "rgb.mp4", obs.rgb, 2))
        instruction = args.instruction or route_instruction(obs.route)
        bridge = setup_bridge(runtime, output, memory, instruction)
        scene = CityNavTools(env, obs, info, trace, append_video, instruction)
        bridge._call = scene.call
        calls = run_tools(bridge, scene, args.vlm_url, args.model, args.max_turns)
    write_json(output / "result.json", {"episode": args.episode, "seed": episode["seed"], "instruction": instruction,
                                       "status": scene.info["status"], "done": scene.done, "events": scene.info["events"],
                                       "sim_ticks": scene.tick_count * 2, "tool_calls": calls, "rgb_video": "rgb.mp4"})


if __name__ == "__main__":
    main()
