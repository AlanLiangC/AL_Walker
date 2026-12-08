"""Local vLLM Tri-View Agent for ABotN-PointBench and ABotN-POIBench.

Calls a local OpenAI-compatible vLLM endpoint (e.g. Qwen2.5-VL-7B-Instruct on
http://127.0.0.1:8878/v1) with stitched [LEFT | FRONT | RIGHT] 3DGS views.
For POIBench, uses `observation.poi_name` to recognize storefront signage and
steer to the physical entrance.
"""
from __future__ import annotations

import base64
from io import BytesIO
import json
import math
import os
import re
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
import requests

from abotn_bench.agents.base import BaseAbotnAgent, fl_to_rf, obs_rgb_uint8
from abotn_evaluator.interface.point_goal import Observation, WaypointPrediction


class VlmAbotnAgent(BaseAbotnAgent):
    """Tri-view VLM navigation agent for Point-Goal and POI-Goal."""

    def __init__(
        self,
        vlm_url: str = "",
        vlm_model: str = "",
        arrive_threshold: float = 0.5,
        step_size: float = 0.85,
        timeout: float = 25.0,
        **kwargs: Any,
    ) -> None:
        super().__init__(arrive_threshold=arrive_threshold)
        self.vlm_url = (vlm_url or os.environ.get("COAP_VLM_URL", "http://127.0.0.1:8878/v1")).rstrip("/")
        self.vlm_model = vlm_model or os.environ.get("COAP_VLM_MODEL", "gpt-roam-qwen")
        self.step_size = float(step_size)
        self.timeout = float(timeout)
        self._memory: list[str] = []
        self._session = requests.Session()
        self._session.trust_env = False  # bypass local proxy for 127.0.0.1
        self.reset()

    def reset(self) -> None:
        self._memory = []
        self.last_debug = {}

    @staticmethod
    def _stitch_triview(images: dict[str, Any]) -> str:
        panels = []
        for label, key in (("LEFT (-90°)", "left"), ("FRONT (0°)", "front"), ("RIGHT (+90°)", "right")):
            arr = obs_rgb_uint8(images[key])
            im = Image.fromarray(arr).resize((320, 284), Image.Resampling.BILINEAR)
            draw = ImageDraw.Draw(im)
            draw.rectangle([4, 4, 118, 24], fill=(10, 18, 36))
            draw.text((8, 7), label, fill=(56, 189, 248))
            panels.append(im)
        canvas = Image.new("RGB", (320 * 3, 284))
        for i, p in enumerate(panels):
            canvas.paste(p, (i * 320, 0))
        buf = BytesIO()
        canvas.save(buf, format="JPEG", quality=82)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def _call_vlm(self, b64_img: str, prompt: str) -> dict[str, Any]:
        payload = {
            "model": self.vlm_model,
            "temperature": 0.1,
            "max_tokens": 220,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are an embodied urban sidewalk navigation controller. "
                        "Always stay on walkable sidewalks/corridors, avoid walls, barriers, vehicles, lawns, and obstacles. "
                        "Return ONLY valid JSON: "
                        '{"heading_deg": float (-90=right, 0=front, +90=left), "step_m": float (0.4..1.2), "arrive": bool, "reason": str}.'
                    ),
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                        {"type": "text", "text": prompt},
                    ],
                },
            ],
        }
        resp = self._session.post(f"{self.vlm_url}/chat/completions", json=payload, timeout=self.timeout)
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"]
        # Strip optional <think>...</think> blocks
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:
            raise ValueError(f"No JSON object in VLM response: {text[:120]}")
        return json.loads(m.group(0))

    def predict(self, observation: Observation) -> WaypointPrediction:
        dist = float(observation.distance_to_goal)
        fwd, left = float(observation.target_position[0]), float(observation.target_position[1])
        goal_deg = math.degrees(math.atan2(left, fwd))  # +left, -right
        poi_name = getattr(observation, "poi_name", "") or ""

        if dist <= self.arrive_threshold:
            return WaypointPrediction(waypoint=np.zeros((5, 2), dtype=np.float32), arrive=True, confidence=1.0)

        b64_img = self._stitch_triview(observation.images)
        mem_txt = " | ".join(self._memory[-3:]) if self._memory else "start"
        if poi_name:
            prompt = (
                f"Task: Navigate to the physical entrance of POI '{poi_name}'.\n"
                f"Coarse direction to POI: {dist:.1f}m at {goal_deg:+.0f}° (+left, -right). Step={observation.step_count}.\n"
                f"Recent actions: {mem_txt}.\n"
                "Inspect the LEFT, FRONT, and RIGHT views for walkable paths and storefront signage for the target POI. "
                "Output JSON with heading_deg (+left, -right), step_m (0.4..1.2), arrive (true only when within 2m of the entrance), reason."
            )
        else:
            prompt = (
                f"Task: Navigate safely along walkable sidewalks/corridors to the point goal.\n"
                f"Target: {dist:.1f}m at {goal_deg:+.0f}° (+left, -right). Step={observation.step_count}.\n"
                f"Recent actions: {mem_txt}.\n"
                "Avoid walls, fences, vehicles, lawns, and static obstacles. "
                "Output JSON with heading_deg (+left, -right), step_m (0.4..1.2), arrive (true only when <0.5m), reason."
            )

        reason = "fallback_goal"
        arrive = False
        try:
            res = self._call_vlm(b64_img, prompt)
            heading_deg = float(np.clip(float(res.get("heading_deg", goal_deg)), -95.0, 95.0))
            step_m = float(np.clip(float(res.get("step_m", self.step_size)), 0.35, 1.25))
            arrive = bool(res.get("arrive", False)) and dist <= max(self.arrive_threshold * 1.4, 2.2)
            reason = str(res.get("reason", ""))[:120]
        except Exception as exc:
            heading_deg = float(np.clip(goal_deg, -75.0, 75.0))
            step_m = min(self.step_size, max(0.35, dist))
            reason = f"vlm_err: {exc}"[:120]

        self._memory.append(f"s{observation.step_count}:{heading_deg:+.0f}°/{step_m:.1f}m")
        rad = math.radians(heading_deg)
        dir_fl = np.array([math.cos(rad), math.sin(rad)], dtype=np.float32)
        steps = np.array([0.45, 0.90, 1.35, 1.80, 2.25], dtype=np.float32) * (step_m / 0.90)
        steps = np.minimum(steps, max(dist, 0.1))
        traj_fl = dir_fl[None, :] * steps[:, None]
        wp_rf = fl_to_rf(traj_fl)

        self.last_debug = {
            "mode": "VLM_POI" if poi_name else "VLM_POINT",
            "poi_name": poi_name,
            "dist_m": round(dist, 3),
            "heading_deg": round(heading_deg, 1),
            "reason": reason,
            "traj_fl": traj_fl.tolist(),
        }
        return WaypointPrediction(
            waypoint=wp_rf,
            arrive=(arrive or dist <= self.arrive_threshold),
            confidence=0.9,
        )
