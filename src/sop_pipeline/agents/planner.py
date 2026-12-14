"""PlannerAgent: deterministic DAG validation and input loading."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sop_pipeline.models import ChapterSpec
from sop_pipeline.static_registry import StaticRegistry, canonical_sha256


@dataclass
class PlannedExecution:
    sop_id: str
    sop_title: str
    chapters: list[ChapterSpec]
    static_registry: StaticRegistry
    campus_profile: dict[str, Any]
    campus_sha256: str
    plan_sha256: str


class PlannerAgent:
    """Validates chapter DAG, loads static/dynamic inputs, and orders execution deterministically."""

    @staticmethod
    def load_and_plan(
        static_registry_path: Path,
        chapter_plan_path: Path,
        campus_profile_path: Path,
        expected_static_version: str = "",
    ) -> PlannedExecution:
        static_registry = StaticRegistry.load(static_registry_path, expected_version=expected_static_version)
        plan_raw = json.loads(chapter_plan_path.read_text(encoding="utf-8"))
        campus_raw = json.loads(campus_profile_path.read_text(encoding="utf-8"))

        specs = [ChapterSpec.from_dict(item) for item in plan_raw["chapters"]]
        by_id = {s.chapter_id: s for s in specs}

        # Topological validation of DAG
        visiting: set[str] = set()
        visited: set[str] = set()
        ordered: list[ChapterSpec] = []

        def visit(ch_id: str) -> None:
            if ch_id in visited:
                return
            if ch_id in visiting:
                raise ValueError(f"Cycle detected in chapter dependency DAG at '{ch_id}'")
            if ch_id not in by_id:
                raise ValueError(f"Unknown chapter dependency '{ch_id}' in chapter_plan.json")
            visiting.add(ch_id)
            for dep in by_id[ch_id].dependencies:
                visit(dep)
            visiting.remove(ch_id)
            visited.add(ch_id)
            ordered.append(by_id[ch_id])

        for spec in sorted(specs, key=lambda s: s.sequence):
            visit(spec.chapter_id)

        return PlannedExecution(
            sop_id=str(plan_raw["sop_id"]),
            sop_title=str(plan_raw["sop_title"]),
            chapters=ordered,
            static_registry=static_registry,
            campus_profile=campus_raw,
            campus_sha256=canonical_sha256(campus_raw),
            plan_sha256=canonical_sha256(plan_raw),
        )
