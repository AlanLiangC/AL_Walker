"""Offline vLLM Policy Architect: synthesizes & repairs AST-safe Code-Only navigation skills."""
from __future__ import annotations

import json
import re
from typing import Any

import requests

from nav_cap.harness.sandbox import AstSandbox, SandboxError
from nav_cap.skills.base import SkillRecord


_ARCHITECT_SYSTEM_PROMPT = """You are an expert robotics & Code-as-Policies (CoaP) architect for AL_Walker urban social navigation.
Your task is to analyze physical-sensor rollout failures and improve our pure-Python Skill Library so inference runs 100% Code-Only with zero ground-truth leakage.

STRICT API CONTRACT (available inside `def apply_skill(api):`):
Read-only getters:
  - ego = api.get_ego_state()
    fields: x, z, y, yaw, speed, yaw_rate, stuck_duration_s, gps_dropout_s, lidar_dropout_ratio, traction_est, robot_radius, robot_max_speed
  - road = api.get_road_geometry()
    fields: s, total_length, center_offset_m (+left/-right), heading_err_rad, curvature_ego, max_curvature,
            next_turn_dist_m, next_turn_angle_rad, left_clear_m, right_clear_m, front_clear_m,
            corridor_width_m, occlusion_edge_ahead, occlusion_dist_m
  - tl = api.get_traffic_light()
    fields: state ("RED"|"YELLOW"|"GREEN"|"STOP_SIGN"|"GUARD_CLOSED"|"YIELD_TRAFFIC"|"NONE"),
            dist_to_stop_line_m, confidence, crosswalk_detected, work_zone_ahead,
            incoming_cross_traffic, cross_traffic_gap_s, stop_sign_cleared, source
  - agents = api.get_dynamic_agents(radius_m=15.0)
    list of items with: x, z, vx, vz, speed, radius, rel_forward, rel_left, dist_m, surface_dist_m, ttc_s,
                        agent_type ("PED"|"BIKE"|"VEH"|"STATIC_TEMP"), is_oncoming, is_crossing
  - groups = api.get_social_groups(radius_m=10.0)
    list of items with: cx, cz, vx, vz, radius, member_count, dist_m
  - scan = api.get_passage_scan()  # None without a relevant, observable straight passage
      scan.options, scan.straight, scan.closing, scan.previous_m (optional previous target)
      Each candidate has offset_m (+left), shift_m, clearance_m, social_m, ground_cost, ground_seen and feasible.
  - goal = api.get_nav_goal()
    fields: dist_m, bearing_rad, remaining_route_m, checkpoints_remaining, mode
  - vlm = api.get_vlm_fact()  # None in code-only mode
  - p = api.current_params()  # FieldParams accumulated from lower-priority skills

Action primitive (ONLY allowed output):
  api.set_field_params(
      v_max=..., k_tangent=..., k_lane=..., k_boundary=..., k_repulse=...,
      w_vortex=..., social_radius=..., lateral_bias=...,
      stop_line_active=..., stop_line_dist_m=..., full_stop_hold=...,
      yield_wait=..., reverse_escape=..., lookahead_scale=...,
      mode_tag="...", reason="..."
  )
  Return True if the skill took effect, else False.

SANDBOX RULES (violating ANY will be rejected):
  1. NO import statements! `math` and `clip(x, lo, hi)` and standard builtins (min, max, abs, len, any, all, sum, sorted, range) are already injected.
  2. NO `while` loops, NO `try/except`, NO `class`, NO `eval/exec/open`, NO leading-underscore attribute access.
  3. Keep code concise, fast (<2ms), physically principled, and avoid overfitting to a single episode ID.

OUTPUT FORMAT:
Return ONLY a valid JSON object (no markdown fences outside JSON):
{
  "diagnosis": "Concise physical root cause of the top failure mode",
  "action": "update_skill" | "add_skill",
  "skill": {
    "name": "ExistingOrNewSkillName",
    "priority": 55,
    "category": "social|geometry|traffic|weather|recovery|cruise",
    "description": "One-sentence summary",
    "source_code": "def apply_skill(api):\\n    ..."
  }
}
"""


class LlmPolicyArchitect:
    """Queries a local OpenAI-compatible vLLM endpoint to propose & repair pure-code skills."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8000/v1",
        model: str = "coap-architect",
        temperature: float = 0.25,
        max_tokens: int = 2200,
        timeout_s: float = 90.0,
        sandbox: AstSandbox | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.sandbox = sandbox or AstSandbox()
        self._http = requests.Session()
        self._http.trust_env = False

    def health_check(self) -> bool:
        try:
            r = self._http.get(f"{self.base_url}/models", timeout=5.0)
            return r.status_code == 200
        except Exception:
            return False

    def _chat(self, messages: list[dict[str, str]]) -> str:
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": messages,
        }
        resp = self._http.post(
            f"{self.base_url}/chat/completions",
            json=payload,
            timeout=self.timeout_s,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        # Strip optional <think>...</think> reasoning blocks emitted by reasoning models
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        return content

    @staticmethod
    def _extract_json(text: str) -> dict[str, Any]:
        # Try fenced json first, then outermost braces
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
        raw = fenced.group(1) if fenced else text
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("No JSON object found in LLM output")
        return json.loads(raw[start : end + 1])

    def propose_skill_patch(
        self,
        failure_report: dict[str, Any],
        current_skills: list[SkillRecord],
        past_rejections: list[str] | None = None,
        max_repair_attempts: int = 3,
    ) -> tuple[SkillRecord, str]:
        """Request a single AST-verified skill update/addition from local vLLM."""
        skills_brief = [
            {
                "name": s.name,
                "priority": s.priority,
                "category": s.category,
                "version": s.version,
                "source_code": s.source_code,
            }
            for s in sorted(current_skills, key=lambda x: x.priority)
        ]

        user_prompt = (
            "Analyze this rollout failure dossier and propose ONE focused skill improvement "
            "(either update one existing skill or add one targeted new skill) to significantly "
            "improve success rate, safety score, and social metrics.\n\n"
            f"FAILURE DOSSIER:\n{json.dumps(failure_report, ensure_ascii=False, separators=(',', ':'))}\n\n"
            f"CURRENT SKILL LIBRARY:\n{json.dumps(skills_brief, ensure_ascii=False, separators=(',', ':'))}\n"
        )
        if past_rejections:
            user_prompt += "\nPREVIOUSLY REJECTED ATTEMPTS (avoid repeating):\n" + "\n".join(past_rejections[-3:])

        base_messages = [
            {"role": "system", "content": _ARCHITECT_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        messages = list(base_messages)

        last_err = ""
        for attempt in range(max_repair_attempts):
            reply = self._chat(messages)
            try:
                parsed = self._extract_json(reply)
                diagnosis = str(parsed.get("diagnosis", ""))
                sk = parsed["skill"]
                name = str(sk["name"]).strip()
                if not re.match(r"^[A-Za-z][A-Za-z0-9_]{2,48}$", name):
                    raise SandboxError(f"Invalid skill name: {name}")
                src = str(sk["source_code"])
                # Static AST sandbox check before accepting candidate
                self.sandbox.compile_skill(src)

                prev = next((s for s in current_skills if s.name == name), None)
                record = SkillRecord(
                    name=name,
                    priority=int(sk.get("priority", prev.priority if prev else 65)),
                    category=str(sk.get("category", prev.category if prev else "social")),
                    description=str(sk.get("description", prev.description if prev else "")),
                    source_code=src,
                    version=(prev.version + 1) if prev else 1,
                    enabled=True,
                    origin="evolved",
                    metrics_note=diagnosis[:160],
                )
                return record, diagnosis
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                messages = list(base_messages) + [
                    {"role": "assistant", "content": reply[:1400]},
                    {
                        "role": "user",
                        "content": (
                            f"Your JSON or skill code failed validation with error: {last_err}. "
                            "Fix ONLY the issue while strictly obeying the AST sandbox rules (no imports, no while, no try/except, valid JSON) "
                            "and return the corrected JSON object."
                        ),
                    },
                ]
        raise RuntimeError(f"LLM failed to produce valid AST-safe skill after {max_repair_attempts} attempts: {last_err}")
