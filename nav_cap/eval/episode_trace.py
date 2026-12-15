"""Record CoaP decisions and existing sensor frames during benchmark episodes."""

from __future__ import annotations

from contextlib import contextmanager
import gzip
import json
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from nav_cap.harness.policy_engine import CodeOnlyPolicyAgent
    from nav_cap.types import ActionCommand, RawSensorBundle


def _metric(value: float) -> float | None:
    return round(float(value), 4) if math.isfinite(value) else None


class EpisodeTrace:
    def __init__(self, directory: Path, stream: TextIO) -> None:
        self.directory = directory
        self.stream = stream

    @classmethod
    @contextmanager
    def record(cls, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        artifact = directory / "trace.jsonl.gz"
        temporary = artifact.with_suffix(".gz.tmp")
        with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=1) as stream:
            yield cls(directory, stream)
        temporary.replace(artifact)

    def _write(self, row: dict[str, Any]) -> None:
        self.stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

    def decision(
        self,
        step: int,
        obs: RawSensorBundle,
        agent: CodeOnlyPolicyAgent,
        action: ActionCommand,
        rgb_jpeg: bytes | None,
    ) -> None:
        world = agent._last_world
        ego, road, traffic = world.ego, world.road, world.traffic
        params = agent._last_params
        frame = None
        if rgb_jpeg is not None:
            frame = self._save_frame(f"frame_{step:05d}.jpg", rgb_jpeg)
        self._write({
            "step": step,
            "sim_s": _metric(obs.sim_time),
            "ego": {"x": _metric(ego.x), "z": _metric(ego.z), "yaw": _metric(ego.yaw),
                    "speed_mps": _metric(ego.speed), "stuck_s": _metric(ego.stuck_duration_s),
                    "obstacle_brake_s": _metric(ego.obstacle_brake_s),
                    "net_progress_4s_m": _metric(ego.net_progress_4s_m)},
            "route": {"remaining_m": _metric(world.goal.remaining_route_m),
                      "center_offset_m": _metric(road.center_offset_m),
                      "heading_error_rad": _metric(road.heading_err_rad),
                      "front_clear_m": _metric(road.front_clear_m),
                      "left_clear_m": _metric(road.left_clear_m),
                      "right_clear_m": _metric(road.right_clear_m),
                      "next_turn_m": _metric(road.next_turn_dist_m),
                      "surface_hazard": _metric(road.surface_hazard_ahead)},
            "traffic": {"state": traffic.state, "source": traffic.source,
                        "stop_line_m": _metric(traffic.dist_to_stop_line_m),
                        "crosswalk": traffic.crosswalk_detected,
                        "stop_sign_cleared": traffic.stop_sign_cleared,
                        "confidence": _metric(traffic.confidence)},
            "skills": agent._last_fired_skills,
            "policy": {"mode": params.mode_tag, "v_max": _metric(params.v_max),
                       "full_stop_hold": params.full_stop_hold, "yield_wait": params.yield_wait,
                       "stop_line_active": params.stop_line_active, "traffic_hold": agent._last_waiting},
            "action": {"throttle": float(action.throttle), "turn": float(action.turn),
                       "brake": action.brake, "shield_reason": action.shield_reason},
            "agents": [{"id": ag.track_id, "type": ag.agent_type,
                        "forward_m": _metric(ag.rel_forward), "left_m": _metric(ag.rel_left),
                        "surface_m": _metric(ag.surface_dist_m), "ttc_s": _metric(ag.ttc_s),
                        "visual_confirmed": ag.visual_confirmed} for ag in world.agents[:12]],
            "detections": [{"category": vd.category, "forward_m": _metric(vd.rel_forward),
                            "left_m": _metric(vd.rel_left), "score": _metric(vd.score),
                            "light": vd.light_color, "bbox": [_metric(x) for x in vd.bbox_norm]}
                           for vd in world.visual_detections[:12]],
            "water_hazard": bool(world.diagnostics.get("water_hazard_ahead")),
            "frame": frame,
        })
        if (step - 1) % 100 == 0:
            self.stream.flush()

    def _save_frame(self, name: str, rgb_jpeg: bytes) -> str:
        frames = self.directory / "frames"
        frames.mkdir(exist_ok=True)
        (frames / name).write_bytes(rgb_jpeg)
        return f"frames/{name}"

    def terminal(self, steps: int, info: dict[str, Any], reason: str, rgb_jpeg: bytes | None) -> None:
        self._write({"terminal": True, "steps": steps, "sim_tick": info.get("simTick"),
                     "reason": reason, "status": info.get("status"),
                     "events": info.get("events", []),
                     "frame": self._save_frame("terminal.jpg", rgb_jpeg) if rgb_jpeg else None})
