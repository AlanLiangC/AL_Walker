"""Controlled read-only Observation APIs and single-exit Action API for Code-Only Skills."""
from __future__ import annotations

from typing import Any

from nav_cap.perception.passage import PassageScan, scan_passages
from nav_cap.types import (
    EgoState,
    FieldParams,
    NavGoal,
    RoadGeometry,
    SemanticFact,
    SocialGroupHull,
    TrackedAgent,
    TrafficLightState,
    VisualDetection,
    WorldState,
)


class SkillApiContext:
    """Sandboxed API surface exposed to every seed and evolved Python skill."""

    def __init__(self, world: WorldState, base_params: FieldParams, *, previous_pass_m: float | None = None) -> None:
        self._previous_pass_m = previous_pass_m
        self._passage_scan: PassageScan | None = None
        self._scanned = False
        self._world = world
        self._params = FieldParams(
            v_max=base_params.v_max,
            k_tangent=base_params.k_tangent,
            k_lane=base_params.k_lane,
            k_boundary=base_params.k_boundary,
            k_repulse=base_params.k_repulse,
            w_vortex=base_params.w_vortex,
            social_radius=base_params.social_radius,
            lateral_bias=base_params.lateral_bias,
            corridor_slack_m=base_params.corridor_slack_m,
            stop_line_active=base_params.stop_line_active,
            stop_line_dist_m=base_params.stop_line_dist_m,
            full_stop_hold=base_params.full_stop_hold,
            yield_wait=base_params.yield_wait,
            reverse_escape=base_params.reverse_escape,
            lookahead_scale=base_params.lookahead_scale,
            exploration_temp=base_params.exploration_temp,
            horizon_scale=base_params.horizon_scale,
            commit_s=base_params.commit_s,
            taboo_weight=base_params.taboo_weight,
            active_skill=base_params.active_skill,
            mode_tag=base_params.mode_tag,
            reason=base_params.reason,
        )
        self._activated = False

    # --- Read-Only Observation Primitives ---
    def get_ego_state(self) -> EgoState:
        return self._world.ego

    def get_road_geometry(self) -> RoadGeometry:
        return self._world.road

    def get_traffic_light(self) -> TrafficLightState:
        return self._world.traffic

    def get_dynamic_agents(self, radius_m: float = 15.0) -> list[TrackedAgent]:
        r = float(radius_m)
        return [a for a in self._world.agents if a.dist_m <= r]

    def get_social_groups(self, radius_m: float = 10.0) -> list[SocialGroupHull]:
        r = float(radius_m)
        return [g for g in self._world.groups if g.dist_m <= r]

    def get_visual_detections(
        self,
        category: str | None = None,
        max_dist_m: float = 15.0,
    ) -> list[VisualDetection]:
        lim = float(max_dist_m)
        out = []
        for d in self._world.visual_detections:
            if d.dist_m > lim and d.category not in ("TRAFFIC_LIGHT", "STOP_SIGN"):
                continue
            if category is not None and d.category != category:
                continue
            out.append(d)
        return out

    def get_passage_scan(self) -> PassageScan | None:
        """Share one immutable projection per observation across all passing skills."""
        if not self._scanned:
            self._passage_scan = scan_passages(self._world, self._previous_pass_m)
            self._scanned = True
        return self._passage_scan

    def get_nav_goal(self) -> NavGoal:
        return self._world.goal

    def get_vlm_fact(self) -> SemanticFact | None:
        return self._world.vlm_fact

    def current_params(self) -> FieldParams:
        return self._params

    # --- Single Controlled Action Primitive ---
    def set_field_params(self, **kwargs: Any) -> None:
        self._activated = True
        allowed = {
            "v_max",
            "k_tangent",
            "k_lane",
            "k_boundary",
            "k_repulse",
            "w_vortex",
            "social_radius",
            "lateral_bias",
            "corridor_slack_m",
            "stop_line_active",
            "stop_line_dist_m",
            "full_stop_hold",
            "yield_wait",
            "reverse_escape",
            "lookahead_scale",
            "exploration_temp",
            "horizon_scale",
            "commit_s",
            "taboo_weight",
            "mode_tag",
            "reason",
        }
        for key, value in kwargs.items():
            if key not in allowed:
                continue
            if key in ("stop_line_active", "full_stop_hold", "yield_wait", "reverse_escape"):
                setattr(self._params, key, bool(value))
            elif key in ("mode_tag", "reason"):
                setattr(self._params, key, str(value)[:120])
            else:
                setattr(self._params, key, float(value))
        self._params.clamp_safe(self._world.ego.robot_max_speed)

    def reset_step_flag(self) -> None:
        self._activated = False

    @property
    def activated(self) -> bool:
        return self._activated

    def result(self) -> FieldParams:
        return self._params.clamp_safe(self._world.ego.robot_max_speed)
