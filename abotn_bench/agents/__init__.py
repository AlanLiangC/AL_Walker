"""Unified factory for all ABotN-Bench baseline and CoaP agents."""
from __future__ import annotations

from typing import Any

from abotn_bench.agents.base import BaseAbotnAgent


def create_agent(method_id: str, **kwargs: Any) -> BaseAbotnAgent:
    mid = method_id.lower().strip()
    if mid == "direct":
        from abotn_bench.agents.heuristic import DirectGoalAgent
        return DirectGoalAgent(**kwargs)
    if mid == "random":
        from abotn_bench.agents.heuristic import FixedRandomAgent
        return FixedRandomAgent(**kwargs)
    if mid == "citywalker":
        from abotn_bench.agents.citywalker import CityWalkerAbotnAgent
        return CityWalkerAbotnAgent(**kwargs)
    if mid == "socialnav":
        from abotn_bench.agents.socialnav import SocialNavAbotnAgent
        return SocialNavAbotnAgent(**kwargs)
    if mid in ("gnm", "vint", "nomad"):
        from abotn_bench.agents.visualnav import VisualNavAbotnAgent
        return VisualNavAbotnAgent(method=mid, **kwargs)
    if mid in ("mbra", "s2e-bc", "flowpilot"):
        from abotn_bench.agents.extra_pointgoal import ExtraPointGoalAbotnAgent
        return ExtraPointGoalAbotnAgent(method=mid, **kwargs)
    if mid == "vlm-agent":
        from abotn_bench.agents.vlm_agent import VlmAbotnAgent
        return VlmAbotnAgent(**kwargs)
    if mid == "coap":
        from abotn_bench.agents.coap_agent import CoapAbotnAgent
        return CoapAbotnAgent(**kwargs)
    raise ValueError(f"Unknown ABotN-Bench method_id: {method_id!r}")
