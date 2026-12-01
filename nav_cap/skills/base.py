"""Skill metadata & pure-code contract for the versioned CoaP Skill Library."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class SkillRecord:
    """A single AST-verified, pure-Python navigation skill stored in the Skill Library."""
    name: str
    priority: int                 # Higher executes later (overrides lower priority) or layered composition
    category: str                 # "cruise" | "geometry" | "social" | "traffic" | "weather" | "recovery"
    description: str
    source_code: str
    version: int = 1
    enabled: bool = True
    origin: str = "seed"          # "seed" | "evolved"
    metrics_note: str = ""
    params: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillRecord":
        return cls(
            name=str(data["name"]),
            priority=int(data["priority"]),
            category=str(data.get("category", "social")),
            description=str(data.get("description", "")),
            source_code=str(data["source_code"]),
            version=int(data.get("version", 1)),
            enabled=bool(data.get("enabled", True)),
            origin=str(data.get("origin", "seed")),
            metrics_note=str(data.get("metrics_note", "")),
            params=dict(data.get("params", {})),
        )
