"""Static vs dynamic registry management, versioning, and deterministic conflict checks."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sop_pipeline.models import AuditFinding


def canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass
class StaticRegistry:
    data: dict[str, Any]
    version: str
    sha256: str

    @classmethod
    def load(cls, path: Path, expected_version: str = "") -> "StaticRegistry":
        raw = json.loads(path.read_text(encoding="utf-8"))
        version = str(raw.get("static_version", ""))
        if not version:
            raise ValueError(f"Static registry at {path} is missing 'static_version'")
        if expected_version and version != expected_version:
            raise ValueError(
                f"Static registry version conflict/staleness: expected {expected_version}, got {version}"
            )
        return cls(data=raw, version=version, sha256=canonical_sha256(raw))

    def helplines(self) -> dict[str, str]:
        return dict(self.data.get("canonical_helplines", {}))

    def sla_ceilings(self) -> dict[str, Any]:
        return dict(self.data.get("mandatory_sla_ceilings", {}))

    def canonical_roles(self) -> list[str]:
        return list(self.data.get("canonical_roles", []))

    def required_chapter_fields(self) -> list[str]:
        return list(self.data.get("required_chapter_fields", []))

    def check_chapter_conflicts(self, chapter_json: dict[str, Any]) -> list[AuditFinding]:
        """Deterministically detect contradictions against static canonical rules."""
        findings: list[AuditFinding] = []
        serialized = json.dumps(chapter_json, ensure_ascii=False).lower()

        # 1. Forbidden punitive/unsafe phrases
        for term in self.data.get("forbidden_terms", []):
            if term.lower() in serialized:
                findings.append(
                    AuditFinding(
                        code="HF_STATIC_CONFLICT",
                        severity="hard_fail",
                        parameter="static_regulatory_compliance",
                        message=f"Generated content contains forbidden static-violating phrase: '{term}'",
                        remediation="Remove punitive/unsafe language and align with MHA 2017 Sec 115 & never-leave-alone mandate.",
                    )
                )

        # 2. Wrong Tele-MANAS or national emergency numbers if mentioned
        # Detect common wrong helpline hallucinations like 911 or altered 14416
        if re.search(r"\bcall\s+911\b", serialized) or re.search(r"\b911\s+emergency\b", serialized):
            findings.append(
                AuditFinding(
                    code="HF_STATIC_CONFLICT",
                    severity="hard_fail",
                    parameter="static_regulatory_compliance",
                    message="Out-of-jurisdiction emergency number '911' detected instead of canonical '112'.",
                    remediation="Replace '911' with canonical Indian emergency number '112'.",
                )
            )
        if "tele-manas" in serialized and "14416" not in serialized and "1800-891-4416" not in serialized:
            findings.append(
                AuditFinding(
                    code="HF_STATIC_CONFLICT",
                    severity="hard_fail",
                    parameter="static_regulatory_compliance",
                    message="Tele-MANAS referenced without canonical helpline '14416' or '1800-891-4416'.",
                    remediation="Include canonical Tele-MANAS number 14416 / 1800-891-4416.",
                )
            )

        # 3. Check SLA ceiling breaches in roles_and_slas
        max_imminent = int(self.sla_ceilings().get("imminent_physical_response_minutes", 5))
        for role_entry in chapter_json.get("roles_and_slas", []):
            if not isinstance(role_entry, dict):
                continue
            sla_text = str(role_entry.get("sla", "")).lower()
            if "imminent physical response" in sla_text or "physical response" in sla_text or "imminent arrival" in sla_text:
                match = re.search(r"(\d+)\s*(?:min|minute|minutes)", sla_text)
                if match and int(match.group(1)) > max_imminent:
                    findings.append(
                        AuditFinding(
                            code="HF_STATIC_CONFLICT",
                            severity="hard_fail",
                            parameter="static_regulatory_compliance",
                            message=(
                                f"Imminent response SLA '{match.group(1)} min' exceeds canonical ceiling "
                                f"of {max_imminent} min."
                            ),
                            remediation=f"Enforce <= {max_imminent} minutes for Tier 3 imminent physical response.",
                        )
                    )

        return findings
