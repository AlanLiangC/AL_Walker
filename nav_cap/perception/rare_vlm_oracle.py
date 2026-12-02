"""Rare-Event Async VLM Semantic Oracle (L3 perception fallback, target <2% frames).

Invoked ONLY in `code+rare-vlm` mode when RGB is available AND a strict
uncertainty/event gate triggers (e.g., approaching an ambiguous crosswalk/signal,
unknown static blockage, or prolonged stuck > 4s), subject to a strict cooldown.
Outputs structured SemanticFact JSON (NEVER raw motor actions), non-blocking so
the 20 Hz Code-Only control loop never stalls.
"""
from __future__ import annotations

import base64
from io import BytesIO
import json
import re
import threading
import time
from typing import Any

import numpy as np
from PIL import Image
import requests

from nav_cap.types import EgoState, RawSensorBundle, RoadGeometry, SemanticFact, TrafficLightState


_VLM_SYSTEM_PROMPT = (
    "You are an urban sidewalk robot visual perception module. "
    "Analyze the front RGB image strictly for traffic semantics and return ONLY one JSON object "
    "with keys: signal (RED|YELLOW|GREEN|STOP_SIGN|GUARD_CLOSED|YIELD|NONE), "
    "crosswalk_ahead (bool), work_zone_ahead (bool), "
    "crowd_pattern (NONE|QUEUE|CHAT_CIRCLE|ONCOMING_NARROW|CROSSING_FLOW), "
    "suggested_side (NONE|LEFT|RIGHT|WAIT), confidence (0..1 float), rationale (<=12 words)."
)


class RareVlmOracleSkill:
    """Strict event-gated, cooldown-throttled, non-blocking local vLLM Vision oracle."""

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.base_url = str(cfg.get("base_url", "http://127.0.0.1:8000/v1")).rstrip("/")
        self.model = str(cfg.get("model", "coap-architect"))
        self.timeout_s = float(cfg.get("timeout_s", 2.5))
        self.cooldown_s = float(cfg.get("cooldown_s", 3.5))
        self.min_cv_confidence = float(cfg.get("min_cv_confidence", 0.65))
        self.stuck_trigger_s = float(cfg.get("stuck_trigger_s", 4.0))
        self.max_tokens = int(cfg.get("max_tokens", 160))
        self.temperature = float(cfg.get("temperature", 0.0))
        self._http = requests.Session()
        self._http.trust_env = False
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._last_call_sim_time = -999.0
            self._latest_fact: SemanticFact | None = None
            self._inflight = False
            self._total_calls = 0
            self._total_success = 0
            self._total_frames = 0
            self._last_trigger_reason = ""
            self._last_latency_ms = 0.0

    def _should_trigger(
        self,
        ego: EgoState,
        road: RoadGeometry,
        traffic: TrafficLightState,
        obs: RawSensorBundle,
    ) -> str:
        if not self.enabled or obs.rgb is None:
            return ""
        if self._inflight:
            return ""
        if (obs.sim_time - self._last_call_sim_time) < self.cooldown_s:
            return ""
        # 1. Approaching crosswalk/intersection with uncertain CV signal reading
        if traffic.crosswalk_detected and traffic.dist_to_stop_line_m < 11.0 and traffic.confidence < self.min_cv_confidence:
            return "ambiguous_crosswalk_signal"
        # 2. Suspected work zone or unmapped blockage directly ahead
        if (traffic.work_zone_ahead or road.front_clear_m < 2.4) and ego.stuck_duration_s > 1.2:
            return "ambiguous_blockage_or_workzone"
        # 3. Prolonged non-waiting stall
        if ego.stuck_duration_s >= self.stuck_trigger_s:
            return "prolonged_stall_diagnosis"
        return ""

    @staticmethod
    def _encode_jpeg_b64(rgb: np.ndarray) -> str:
        img = Image.fromarray(rgb)
        img.thumbnail((512, 288))
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=82)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @staticmethod
    def _parse_fact(text: str, sim_time: float) -> SemanticFact | None:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except Exception:
            return None
        sig = str(data.get("signal", "NONE")).upper()
        if sig not in {"RED", "YELLOW", "GREEN", "STOP_SIGN", "GUARD_CLOSED", "YIELD", "NONE"}:
            sig = "NONE"
        crowd = str(data.get("crowd_pattern", "NONE")).upper()
        if crowd not in {"NONE", "QUEUE", "CHAT_CIRCLE", "ONCOMING_NARROW", "CROSSING_FLOW"}:
            crowd = "NONE"
        side = str(data.get("suggested_side", "NONE")).upper()
        if side not in {"NONE", "LEFT", "RIGHT", "WAIT"}:
            side = "NONE"
        ttl = 2.5 if sig in {"RED", "YELLOW", "GREEN", "GUARD_CLOSED"} else 6.0
        return SemanticFact(
            timestamp=sim_time,
            ttl_s=ttl,
            signal=sig,  # type: ignore[arg-type]
            crosswalk_ahead=bool(data.get("crosswalk_ahead", False)),
            work_zone_ahead=bool(data.get("work_zone_ahead", False)),
            crowd_pattern=crowd,  # type: ignore[arg-type]
            suggested_side=side,  # type: ignore[arg-type]
            confidence=float(np.clip(float(data.get("confidence", 0.7)), 0.0, 1.0)),
            rationale=str(data.get("rationale", ""))[:120],
        )

    def _call_worker(self, rgb_copy: np.ndarray, sim_time: float, reason: str) -> None:
        t0 = time.perf_counter()
        fact: SemanticFact | None = None
        try:
            b64 = self._encode_jpeg_b64(rgb_copy)
            payload = {
                "model": self.model,
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [
                    {"role": "system", "content": _VLM_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": f"Trigger={reason}. Return JSON only."},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        ],
                    },
                ],
            }
            resp = self._http.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            fact = self._parse_fact(content, sim_time)
        except Exception:
            fact = None
        finally:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            with self._lock:
                self._inflight = False
                self._last_latency_ms = dt_ms
                if fact is not None:
                    self._latest_fact = fact
                    self._total_success += 1

    def maybe_query(
        self,
        ego: EgoState,
        road: RoadGeometry,
        traffic: TrafficLightState,
        obs: RawSensorBundle,
        *,
        blocking: bool = False,
    ) -> SemanticFact | None:
        self._total_frames += 1
        reason = self._should_trigger(ego, road, traffic, obs)
        if reason and obs.rgb is not None:
            with self._lock:
                self._inflight = True
                self._last_call_sim_time = obs.sim_time
                self._total_calls += 1
                self._last_trigger_reason = reason
            rgb_copy = obs.rgb.copy()
            if blocking:
                self._call_worker(rgb_copy, obs.sim_time, reason)
            else:
                th = threading.Thread(
                    target=self._call_worker,
                    args=(rgb_copy, obs.sim_time, reason),
                    daemon=True,
                )
                th.start()

        with self._lock:
            if self._latest_fact and (obs.sim_time - self._latest_fact.timestamp) <= self._latest_fact.ttl_s:
                return self._latest_fact
            return None

    def stats(self) -> dict[str, Any]:
        with self._lock:
            rate = (100.0 * self._total_calls / max(1, self._total_frames))
            return {
                "enabled": self.enabled,
                "total_frames": self._total_frames,
                "vlm_calls": self._total_calls,
                "vlm_success": self._total_success,
                "vlm_call_rate_pct": round(rate, 3),
                "last_trigger_reason": self._last_trigger_reason,
                "last_latency_ms": round(self._last_latency_ms, 1),
                "rationale": self._latest_fact.rationale if self._latest_fact else "",
                "inflight": self._inflight,
            }
