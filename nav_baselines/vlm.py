"""CityNav's VLMnav-style baseline with an annotated action menu and local VLM."""
from __future__ import annotations

import base64
import json
import math

import cv2
import numpy as np
import requests

from nav_baselines.classic import command, obstacle_points, relative, route_target, track_waypoint
from nav_baselines.vlm_agent import resolve_served_model


class VlmWaypoints:
    def __init__(self, url: str, model: str, interval: float = 0.8, *, explain: bool = False):
        self.url = url.rstrip("/")
        self.interval = interval
        self.http = requests.Session()
        self.http.trust_env = False
        self.model = resolve_served_model(self.http, self.url, model)
        self.next_query = 0.0
        self.target = None
        self.rotation = 0.0
        self.decisions = []
        self.explain = explain
        self.last_prediction = None

    @property
    def next_sample(self) -> float:
        return self.next_query

    def reset_episode(self, **_):
        self.next_query = 0.0
        self.target = None
        self.rotation = 0.0
        self.decisions = []
        self.last_prediction = None

    def reset(self, **kwargs):
        return self.reset_episode(**kwargs)

    def close(self):
        self.http.close()

    def _choose(self, world, obs):
        if obs.rgb is None:
            raise RuntimeError("The VLM harness requires rendered RGB")
        rgb = obs.rgb
        height, width = rgb.shape[:2]
        focal = width / (2 * math.tan(math.radians(obs.rgb_fov_deg / 2)))
        annotated = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        points = obstacle_points(world, obs)
        labels = {0: "wait", 1: "turn left in place", 2: "turn right in place"}
        candidates = {}
        image_points = {}
        for angle_deg in (-32, -18, 0, 18, 32):
            angle = math.radians(angle_deg)
            ray = np.asarray([math.cos(angle), math.sin(angle)])
            longitudinal = points @ ray
            lateral = points @ np.array([-ray[1], ray[0]])
            blocked = (longitudinal > 0.12) & (np.abs(lateral) < world.ego.robot_radius + 0.10)
            room = min(2.0, float(longitudinal[blocked].min()) - world.ego.robot_radius - 0.15) if blocked.any() else 2.0
            if room < 0.60:
                continue
            forward, left = room * ray
            camera_forward = forward - 0.25
            if camera_forward <= 0.1:
                continue
            u = int(width / 2 - focal * left / camera_forward)
            v = int(height / 2 + focal * 0.66 / camera_forward)
            if not (12 <= u < width - 12 and 12 <= v < height - 12):
                continue
            index = len(labels)
            candidates[index] = (float(forward), float(left))
            image_points[index] = (u / width, v / height)
            labels[index] = f"forward {room:.1f} m at {angle_deg:+d} degrees left"
            cv2.circle(annotated, (u, v), 14, (0, 75, 255), -1, cv2.LINE_AA)
            cv2.putText(annotated, str(index), (u - 6, v + 6), cv2.FONT_HERSHEY_SIMPLEX,
                        0.55, (255, 255, 255), 2, cv2.LINE_AA)
        ok, jpg = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            raise RuntimeError("Could not encode VLM annotation")
        fwd, left = route_target(world, lookahead=3.0, max_macro_horizon=10.0)
        bearing = math.degrees(math.atan2(left, fwd))
        track_tag = getattr(obs, "eval_track", "track-c")
        hint_line = f" Macro navigation guidance: {obs.guidance_hint}" if getattr(obs, "guidance_hint", "") else ""
        has_pub_map = (track_tag == "track-b" and getattr(obs, "public_map_rgb", None) is not None)
        map_note = (
            " The second image is a public top-down street map showing the broad blue navigation corridor, "
            "destination pin (red), and your current GPS arrow (blue)."
            if has_pub_map
            else ""
        )
        prompt = (
            f"Choose the next action for a sidewalk delivery robot ({track_tag}). Follow the route, stay on the "
            "sidewalk, cross only at legal open crosswalks, stop for red lights and stop signs, "
            "and yield to people and bicycles. Negative angles point right; positive angles point left. "
            f"The next legal waypoint lies {math.hypot(fwd, left):.1f} m away at {bearing:+.0f} degrees left relative to the robot."
            f"{hint_line}{map_note} "
            f"These are the available action IDs: {json.dumps(labels)}. "
            'Output only a JSON object of the form {"action": 0}, replacing 0 with your choice.'
        )
        content_items: list[dict] = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}},
        ]
        if has_pub_map:
            ok_m, map_jpg = cv2.imencode(".jpg", cv2.cvtColor(obs.public_map_rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 82])
            if ok_m:
                content_items.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(map_jpg).decode()}})
        payload = {
            "model": self.model, "temperature": 0, "max_tokens": 32,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": content_items}],
        }
        if self.explain:
            payload["max_tokens"] = 96
            payload["messages"][0]["content"][0]["text"] = prompt.rsplit("Output only", 1)[0] + (
                'Return {"action": <candidate ID>, "summary": "<one short situational reason>"}.'
            )
        response = self.http.post(self.url + "/chat/completions", json=payload, timeout=90)
        response.raise_for_status()
        reply = response.json()["choices"][0]["message"]["content"]
        try:
            decoded = json.loads(reply)
            pick = decoded["action"]
        except (TypeError, ValueError, KeyError):
            decoded = {}
            pick = None
        valid = type(pick) is int and pick in labels
        if not valid:
            pick = 0
        self.decisions.append({"time_s": obs.sim_time, "action_id": pick, "valid": valid, "response": reply,
                               "route_bearing_deg": bearing, "options": labels})
        self.last_prediction = {"goal_m": (fwd, left), "waypoint_m": candidates.get(pick),
                                "menu": [{"id": key, "name": label, "image_xy": image_points.get(key),
                                          "point_m": candidates.get(key)}
                                         for key, label in labels.items()],
                                "selected": pick, "response": reply,
                                "decision": str(decoded.get("summary", ""))[:240]}

        self.target = None
        self.rotation = {1: 0.9, 2: -0.9}.get(pick, 0.0)
        if pick in candidates:
            forward, left = candidates[pick]
            ego = world.ego
            sine, cosine = math.sin(ego.yaw), math.cos(ego.yaw)
            self.target = (ego.x + sine * forward - cosine * left, ego.z - cosine * forward - sine * left)

    def act(self, world, obs):
        self.last_prediction = None
        if obs.sim_time + 1e-6 >= self.next_query and obs.rgb is not None:
            self._choose(world, obs)
            self.next_query = obs.sim_time + self.interval
        if self.target is None:
            return command(world, 0.0, self.rotation)
        return track_waypoint(world, relative(world.ego, self.target[0] - world.ego.x, self.target[1] - world.ego.z))
