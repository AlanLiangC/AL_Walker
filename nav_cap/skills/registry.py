"""Versioned SkillRegistry managing seed and evolved AST-verified Code-Only skills."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from nav_cap import COAP_VERSION
from nav_cap.harness.api_primitives import SkillApiContext
from nav_cap.harness.sandbox import AstSandbox
from nav_cap.skills.base import SkillRecord
from nav_cap.skills.seed_skills import build_seed_skills


DEFAULT_REGISTRY_PATH = Path(__file__).resolve().parent / "evolved" / "skill_registry.json"


class SkillRegistry:
    """Loads, validates, compiles, versions, and persists the pure-code Skill Library."""

    def __init__(
        self,
        registry_path: Path | str | None = None,
        sandbox: AstSandbox | None = None,
    ) -> None:
        self.registry_path = Path(registry_path) if registry_path else DEFAULT_REGISTRY_PATH
        self.sandbox = sandbox or AstSandbox()
        self._skills: dict[str, SkillRecord] = {}
        self._compiled: dict[str, Callable[[SkillApiContext], bool]] = {}
        self.version: int = 0
        self.evolution_history: list[dict[str, Any]] = []
        self.load_or_init()

    def load_or_init(self) -> None:
        if self.registry_path.exists():
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            self.version = int(data.get("version", 0))
            self.evolution_history = list(data.get("history", []))
            self._skills.clear()
            self._compiled.clear()
            for item in data.get("skills", []):
                rec = SkillRecord.from_dict(item)
                self.register(rec, save=False)
        else:
            self._skills.clear()
            self._compiled.clear()
            for rec in build_seed_skills():
                self.register(rec, save=False)
            self.version = COAP_VERSION
            self.save()

    def register(self, record: SkillRecord, *, save: bool = True) -> None:
        fn = self.sandbox.compile_skill(record.source_code)
        self._skills[record.name] = record
        self._compiled[record.name] = fn
        if save:
            self.save()

    def get(self, name: str) -> SkillRecord | None:
        return self._skills.get(name)

    def ordered_skills(self) -> list[tuple[SkillRecord, Callable[[SkillApiContext], bool]]]:
        items = [
            (rec, self._compiled[rec.name])
            for rec in self._skills.values()
            if rec.enabled and rec.name in self._compiled
        ]
        items.sort(key=lambda pair: (pair[0].priority, pair[0].name))
        return items

    def snapshot_records(self) -> list[SkillRecord]:
        return [SkillRecord.from_dict(r.to_dict()) for r in self._skills.values()]

    def restore_records(self, records: list[SkillRecord], version: int, *, save: bool = True) -> None:
        self._skills.clear()
        self._compiled.clear()
        for r in records:
            self.register(r, save=False)
        self.version = version
        if save:
            self.save()

    def save(self) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(self._skills.values(), key=lambda r: (r.priority, r.name))
        payload = {
            "version": self.version,
            "skills": [r.to_dict() for r in ordered],
            "history": self.evolution_history,
        }
        self.registry_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def summary(self) -> list[dict[str, Any]]:
        ordered = sorted(self._skills.values(), key=lambda r: (r.priority, r.name))
        return [
            {
                "name": r.name,
                "priority": r.priority,
                "category": r.category,
                "version": r.version,
                "origin": r.origin,
                "enabled": r.enabled,
                "description": r.description,
                "source_code": r.source_code,
            }
            for r in ordered
        ]
