"""Event-Triggered System-2 Local VLM Routing Advisor for CoaP v19+VLM ablation.

Strictly optional (disabled by default in canonical No-VLM CoaP v19).
Queries a local OpenAI-compatible VLM endpoint (Qwen2.5-VL-7B-Instruct via
`scripts/serve_vllm.sh --fast-7b --port 8878`) ONLY on rare ambiguous frames
(wide outdoor car intersections / road-vs-walkway ambiguity, or indoor multi-room
dead-end forks) to return structured high-level routing facts that bias CoaP's
pure-sensor OnlineSemanticMap while preserving 100% Zero-GT safety execution.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import math
import re
import time
from typing import Any, Optional

import cv2
import numpy as np
import requests


@dataclass
class VlmRoutingHint:
    """Structured System-2 visual routing advice (never raw motor actions)."""

    timestamp: float = 0.0
    is_car_intersection: bool = False
    is_pedestrian_walkway_ahead: bool = False
    crosswalk_side: str = "NONE"          # LEFT | STRAIGHT | RIGHT | BOTH_SIDES | NONE
    safe_route_side: str = "STRAIGHT"     # LEFT | STRAIGHT | RIGHT
    preferred_left_rad: float = 0.0       # signed +left / -right bias angle
    avoid_straight_road: bool = False
    strength: float = 0.0
    reason: str = ""
    latency_ms: float = 0.0


class EventTriggeredVlmAdvisor:
    """Rare-query local VLM advisor using crisp 512x448 front (or 3-view) RGB frames."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8878/v1",
        model_name: str = "gpt-roam-qwen",
        timeout_s: float = 10.0,
        max_queries_per_episode: int = 5,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = str(model_name)
        self.timeout_s = float(timeout_s)
        self.max_queries_per_episode = int(max_queries_per_episode)

        self._session = requests.Session()
        self._session.trust_env = False
        self.available = self._probe()
        self._ep_queries = 0
        self._last_query_step = -999
        self._total_queries = 0
        self._total_latency_ms = 0.0

    def _probe(self) -> bool:
        try:
            r = self._session.get(f"{self.base_url}/models", timeout=2.5)
            if r.status_code == 200:
                data = r.json().get("data", [])
                if data and not any(m.get("id") == self.model_name for m in data):
                    self.model_name = str(data[0].get("id", self.model_name))
                return True
        except Exception:
            return False
        return False

    def reset(self) -> None:
        self._ep_queries = 0
        self._last_query_step = -999

    def stats(self) -> dict[str, Any]:
        avg_ms = self._total_latency_ms / max(1, self._total_queries)
        return {
            "available": self.available,
            "model": self.model_name,
            "ep_queries": self._ep_queries,
            "total_queries": self._total_queries,
            "avg_latency_ms": round(avg_ms, 1),
        }

    @staticmethod
    def _encode_front_b64(rgbs: dict[str, np.ndarray], size: tuple[int, int] = (512, 448)) -> str:
        img = rgbs.get("front")
        if img is None or img.size == 0:
            return ""
        resized = cv2.resize(img, size, interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", cv2.cvtColor(resized, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""

    @staticmethod
    def _encode_triview_b64(rgbs: dict[str, np.ndarray]) -> str:
        """Stitch crisp [LEFT | FRONT | RIGHT] (1056x320) for indoor multi-room doorway reasoning."""
        panels = []
        for label, key in (("LEFT", "left"), ("FRONT", "front"), ("RIGHT", "right")):
            img = rgbs.get(key)
            if img is None or img.size == 0:
                panel = np.zeros((320, 352, 3), dtype=np.uint8)
            else:
                panel = cv2.resize(img, (352, 320), interpolation=cv2.INTER_AREA)
            cv2.rectangle(panel, (0, 0), (110, 26), (20, 20, 20), -1)
            cv2.putText(panel, label, (8, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 0), 2, cv2.LINE_AA)
            panels.append(panel)
        pano = np.concatenate(panels, axis=1)
        ok, buf = cv2.imencode(".jpg", cv2.cvtColor(pano, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), 84])
        return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any]:
        text = text.strip()
        if "```" in text:
            m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
            if m:
                text = m.group(1)
        m2 = re.search(r"\{.*\}", text, flags=re.S)
        if m2:
            try:
                return json.loads(m2.group(0))
            except Exception:
                return {}
        return {}

    def maybe_advise(
        self,
        *,
        step_idx: int,
        is_indoor: bool,
        dist_m: float,
        goal_left_rad: float,
        rgbs: dict[str, np.ndarray],
        surface_hazard: float,
        detour_ratio: float,
        intersection_mode: bool,
        stall_steps: int,
    ) -> Optional[VlmRoutingHint]:
        """Query local VLM strictly on rare ambiguous triggers."""
        if not self.available or self._ep_queries >= self.max_queries_per_episode:
            return None
        if dist_m < (2.5 if is_indoor else 6.0):
            return None

        min_gap = 14 if is_indoor else 7
        if (step_idx - self._last_query_step) < min_gap:
            return None

        if is_indoor:
            trigger = (step_idx >= 12) and (detour_ratio >= 1.75 or stall_steps >= 2)
        else:
            # Fire on Outdoor ONLY when SAN sees roadway/hazard ahead or intersection mode is active!
            trigger = (
                (surface_hazard >= 0.8 and (step_idx <= 4 or (step_idx % 8 == 0) or intersection_mode))
                or (intersection_mode and step_idx <= 16)
                or (stall_steps >= 2)
            )
        if not trigger:
            return None

        b64 = self._encode_triview_b64(rgbs) if is_indoor else self._encode_front_b64(rgbs)
        if not b64:
            return None

        goal_deg = math.degrees(goal_left_rad)
        goal_dir_str = (
            f"{abs(goal_deg):.0f} deg to the LEFT"
            if goal_deg > 10.0
            else (f"{abs(goal_deg):.0f} deg to the RIGHT" if goal_deg < -10.0 else "STRAIGHT AHEAD")
        )

        if is_indoor:
            prompt = (
                f"Indoor home robot camera views [LEFT | FRONT | RIGHT]. Goal is {dist_m:.1f}m away, {goal_dir_str}. "
                f"Which view shows the clearest open doorway or hallway exit (not a wall/bed/cabinet)? "
                f"Output ONLY compact JSON: "
                f'{{"doorway_side":"LEFT"|"STRAIGHT"|"RIGHT"|"NONE","dead_end_ahead":true|false}}'
            )
        else:
            prompt = (
                f"You are a pedestrian navigation safety judge looking at the robot's FRONT camera view. "
                f"The goal is {dist_m:.1f}m away, {goal_dir_str}. "
                f"Look carefully at the ground directly ahead, white zebra crosswalk stripes, asphalt motor road, traffic lights, cars, or tiled/brick pedestrian sidewalks. "
                f"Never jaywalk diagonally across an unstriped multi-lane car intersection; prefer following a white zebra crosswalk or sidewalk edge! "
                f"Output ONLY compact JSON with NO extra text: "
                f'{{"surface":"CAR_ROAD_INTERSECTION"|"CAR_ROAD_STREET"|"PEDESTRIAN_WALKWAY"|"PARK_PATH",'
                f'"zebra_location":"LEFT"|"RIGHT"|"BOTH_SIDES"|"STRAIGHT"|"NONE",'
                f'"safe_action":"FOLLOW_LEFT_CROSSWALK"|"FOLLOW_RIGHT_CROSSWALK"|"GO_STRAIGHT"|"KEEP_LEFT_SIDEWALK"|"KEEP_RIGHT_SIDEWALK"}}'
            )

        t0 = time.perf_counter()
        try:
            payload = {
                "model": self.model_name,
                "temperature": 0.0,
                "max_tokens": 96,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
            }
            resp = self._session.post(f"{self.base_url}/chat/completions", json=payload, timeout=self.timeout_s)
            if resp.status_code != 200:
                return None
            content = resp.json()["choices"][0]["message"]["content"]
        except Exception:
            return None

        lat_ms = (time.perf_counter() - t0) * 1000.0
        self._ep_queries += 1
        self._last_query_step = step_idx
        self._total_queries += 1
        self._total_latency_ms += lat_ms

        parsed = self._parse_json(content)
        if not parsed:
            return None

        if is_indoor:
            side = str(parsed.get("doorway_side", "NONE")).upper()
            dead = bool(parsed.get("dead_end_ahead", False))
            if side == "LEFT":
                ang, strength = math.radians(52.0), (1.5 if dead else 1.0)
            elif side == "RIGHT":
                ang, strength = math.radians(-52.0), (1.5 if dead else 1.0)
            elif side == "STRAIGHT":
                ang, strength = 0.0, 0.7
            else:
                return None
            return VlmRoutingHint(
                timestamp=time.time(),
                safe_route_side=side,
                preferred_left_rad=ang,
                avoid_straight_road=False,
                strength=strength,
                reason=f"doorway={side},dead={dead}",
                latency_ms=lat_ms,
            )

        surface = str(parsed.get("surface", "PEDESTRIAN_WALKWAY")).upper()
        zebra = str(parsed.get("zebra_location", "NONE")).upper()
        action = str(parsed.get("safe_action", "GO_STRAIGHT")).upper()

        is_inter = (surface == "CAR_ROAD_INTERSECTION")
        is_walk = surface in ("PEDESTRIAN_WALKWAY", "PARK_PATH")

        # Only apply strong anti-jaywalk intersection bias when VLM explicitly detects a CAR_ROAD_INTERSECTION
        # AND a crosswalk/sidewalk routing side on multi-lane crossings (dist >= 13m), never on short straight legs!
        if is_inter and zebra != "NONE" and dist_m >= 13.0:
            if "LEFT" in action or (zebra == "LEFT" and "RIGHT" not in action):
                ang = math.radians(58.0)
                safe_side = "LEFT"
                avoid_road = (zebra != "STRAIGHT")
                strength = 1.4
            elif "RIGHT" in action or (zebra == "RIGHT" and "LEFT" not in action):
                ang = math.radians(-58.0)
                safe_side = "RIGHT"
                avoid_road = (zebra != "STRAIGHT")
                strength = 1.4
            elif zebra == "BOTH_SIDES":
                go_l = goal_left_rad >= 0.0
                ang = math.radians(58.0 if go_l else -58.0)
                safe_side = "LEFT" if go_l else "RIGHT"
                avoid_road = True
                strength = 1.4
            else:
                ang = 0.0
                safe_side = "STRAIGHT"
                avoid_road = False
                strength = 0.0
        elif is_inter and dist_m >= 15.0 and ("LEFT" in action or "RIGHT" in action):
            go_l = "LEFT" in action
            ang = math.radians(46.0 if go_l else -46.0)
            safe_side = "LEFT" if go_l else "RIGHT"
            avoid_road = True
            strength = 1.2
        else:
            ang = 0.0
            safe_side = "STRAIGHT"
            avoid_road = False
            strength = 0.0

        return VlmRoutingHint(
            timestamp=time.time(),
            is_car_intersection=is_inter,
            is_pedestrian_walkway_ahead=is_walk,
            crosswalk_side=zebra,
            safe_route_side=safe_side,
            preferred_left_rad=ang,
            avoid_straight_road=avoid_road,
            strength=strength,
            reason=f"{surface}|{zebra}|{action}",
            latency_ms=lat_ms,
        )
