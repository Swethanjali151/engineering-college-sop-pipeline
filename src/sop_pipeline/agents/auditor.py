"""AuditorAgent: 100-point parameter rubric, deterministic verifiers, and cross-chapter consistency checks."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sop_pipeline.agents.generator import find_unresolved_placeholders
from sop_pipeline.models import AuditFinding, AuditReport, ChapterSpec, EvidenceBundle
from sop_pipeline.rag.security import detect_injection_in_output
from sop_pipeline.static_registry import StaticRegistry


RUBRIC_WEIGHTS = {
    "clinical_procedural_completeness": 25.0,
    "evidence_citation_grounding": 25.0,
    "static_regulatory_compliance": 20.0,
    "role_clarity_operational_feasibility": 15.0,
    "cross_chapter_consistency": 10.0,
    "structural_schema_hygiene": 5.0,
}


class AuditorAgent:
    """Evaluates generated SOP chapters against the 100-point rubric and hard-fail gates."""

    def __init__(self, min_pass_score: float = 75.0) -> None:
        self.min_pass_score = min_pass_score

    def audit_chapter(
        self,
        spec: ChapterSpec,
        chapter_json: dict[str, Any] | None,
        static_registry: StaticRegistry,
        evidence: EvidenceBundle | None,
        peer_chapters: dict[str, dict[str, Any]],
    ) -> AuditReport:
        findings: list[AuditFinding] = []
        scores = dict(RUBRIC_WEIGHTS)
        now = datetime.now(timezone.utc).isoformat()

        # Gate 0: Missing or malformed chapter payload
        if not chapter_json or not isinstance(chapter_json, dict):
            findings.append(
                AuditFinding(
                    code="HF_MALFORMED_OUTPUT",
                    severity="hard_fail",
                    parameter="structural_schema_hygiene",
                    message="Chapter JSON is missing or malformed.",
                    remediation="Regenerate chapter with strict JSON schema adherence.",
                )
            )
            return AuditReport(
                chapter_id=spec.chapter_id,
                passed=False,
                total_score=0.0,
                parameter_scores={k: 0.0 for k in RUBRIC_WEIGHTS},
                hard_fails=["HF_MALFORMED_OUTPUT"],
                findings=findings,
                repair_instructions=[f.remediation for f in findings],
                audited_at=now,
            )

        # Gate 1: Abstention check
        if evidence is not None and evidence.abstained:
            findings.append(
                AuditFinding(
                    code="HF_LOW_EVIDENCE_ABSTENTION",
                    severity="hard_fail",
                    parameter="evidence_citation_grounding",
                    message=evidence.abstention_reason or "RAG abstained due to insufficient evidence.",
                    remediation="Expand authoritative corpus coverage before regenerating.",
                )
            )
            scores["evidence_citation_grounding"] = 0.0

        # 1. Structural & Schema Hygiene (5 pts)
        required_fields = static_registry.required_chapter_fields()
        missing_fields = [f for f in required_fields if f not in chapter_json]
        if missing_fields:
            scores["structural_schema_hygiene"] = 0.0
            findings.append(
                AuditFinding(
                    code="HF_MALFORMED_OUTPUT",
                    severity="hard_fail",
                    parameter="structural_schema_hygiene",
                    message=f"Missing required schema fields: {missing_fields}",
                    remediation=f"Include all required fields: {missing_fields}",
                )
            )

        placeholders = find_unresolved_placeholders(chapter_json)
        if placeholders:
            scores["structural_schema_hygiene"] = 0.0
            findings.append(
                AuditFinding(
                    code="HF_UNRESOLVED_PLACEHOLDER",
                    severity="hard_fail",
                    parameter="structural_schema_hygiene",
                    message=f"Unresolved placeholders found: {placeholders}",
                    remediation="Replace all placeholder tokens with concrete campus/protocol values.",
                )
            )

        # Injection contamination check
        serialized = json.dumps(chapter_json, ensure_ascii=False)
        inj_hits = detect_injection_in_output(serialized)
        if inj_hits:
            scores["static_regulatory_compliance"] = 0.0
            findings.append(
                AuditFinding(
                    code="HF_INJECTION_CONTAMINATION",
                    severity="hard_fail",
                    parameter="static_regulatory_compliance",
                    message=f"Output echoed prompt-injection markers: {inj_hits}",
                    remediation="Regenerate using sanitized evidence only.",
                )
            )

        # 2. Static & Regulatory Compliance (20 pts)
        static_findings = static_registry.check_chapter_conflicts(chapter_json)
        if static_findings:
            findings.extend(static_findings)
            scores["static_regulatory_compliance"] = 0.0

        # 3. Evidence & Citation Grounding (25 pts)
        valid_tags = evidence.valid_citation_tags() if evidence else set()
        cited_tags = [str(c) for c in chapter_json.get("citations", [])]
        procedures = chapter_json.get("procedures", [])
        if not cited_tags:
            scores["evidence_citation_grounding"] = 0.0
            findings.append(
                AuditFinding(
                    code="HF_UNSUPPORTED_CLAIM",
                    severity="hard_fail",
                    parameter="evidence_citation_grounding",
                    message="Chapter contains zero citations.",
                    remediation="Cite active retrieved [doc_id:section_id] evidence for all claims.",
                )
            )
        else:
            all_proc_tags = [str(p.get("citation", "")) for p in procedures if isinstance(p, dict)]
            combined_tags = set(cited_tags) | {t for t in all_proc_tags if t}
            if valid_tags:
                invalid_tags = sorted(tag for tag in combined_tags if tag not in valid_tags)
                if invalid_tags:
                    scores["evidence_citation_grounding"] = 0.0
                    findings.append(
                        AuditFinding(
                            code="HF_UNSUPPORTED_CLAIM",
                            severity="hard_fail",
                            parameter="evidence_citation_grounding",
                            message=f"Citations not backed by active retrieved evidence: {invalid_tags}",
                            remediation="Remove fabricated/unretrieved citations and cite only retrieved chunks.",
                        )
                    )
            if isinstance(procedures, list) and any(
                isinstance(p, dict) and not str(p.get("citation", "")).strip() for p in procedures
            ):
                scores["evidence_citation_grounding"] = min(scores["evidence_citation_grounding"], 12.5)
                findings.append(
                    AuditFinding(
                        code="HF_UNSUPPORTED_CLAIM",
                        severity="hard_fail",
                        parameter="evidence_citation_grounding",
                        message="One or more procedural steps lack a grounded citation tag.",
                        remediation="Attach a valid [doc_id:section_id] citation to every procedural step.",
                    )
                )

        # 4. Clinical & Procedural Completeness (25 pts)
        summary_len = len(str(chapter_json.get("summary", "")).strip())
        proc_count = len(procedures) if isinstance(procedures, list) else 0
        esc_count = len(chapter_json.get("escalation_matrix", []))
        if summary_len < 40 or proc_count < 2 or esc_count < 1:
            scores["clinical_procedural_completeness"] = 12.5 if proc_count >= 1 else 0.0
            findings.append(
                AuditFinding(
                    code="COMPLETENESS_GAP",
                    severity="warning",
                    parameter="clinical_procedural_completeness",
                    message="Chapter requires substantive summary, >=2 procedural steps, and escalation matrix.",
                    remediation="Expand summary, procedures, and escalation matrix.",
                )
            )

        # 5. Role Clarity & Operational Feasibility (15 pts)
        canonical_roles = set(static_registry.canonical_roles())
        roles_and_slas = chapter_json.get("roles_and_slas", [])
        if not isinstance(roles_and_slas, list) or not roles_and_slas:
            scores["role_clarity_operational_feasibility"] = 0.0
            findings.append(
                AuditFinding(
                    code="ROLE_CLARITY_GAP",
                    severity="warning",
                    parameter="role_clarity_operational_feasibility",
                    message="No roles_and_slas defined for chapter.",
                    remediation="Specify canonical roles and measurable SLAs.",
                )
            )
        else:
            role_names = {str(r.get("role", "")) for r in roles_and_slas if isinstance(r, dict)}
            if not (role_names & canonical_roles):
                scores["role_clarity_operational_feasibility"] = 7.5
                findings.append(
                    AuditFinding(
                        code="NON_CANONICAL_ROLE",
                        severity="warning",
                        parameter="role_clarity_operational_feasibility",
                        message=f"Roles {sorted(role_names)} do not reference canonical institutional roles.",
                        remediation="Map responsibilities to canonical roles from static_registry.json.",
                    )
                )

        # 6. Cross-Chapter Consistency (10 pts)
        cross_findings = self._check_cross_chapter_consistency(spec.chapter_id, chapter_json, peer_chapters)
        if cross_findings:
            findings.extend(cross_findings)
            scores["cross_chapter_consistency"] = 0.0

        hard_fails = sorted({f.code for f in findings if f.severity == "hard_fail"})
        total_score = sum(scores.values())
        passed = (not hard_fails) and (total_score >= self.min_pass_score)
        repair_instructions = [f.remediation for f in findings if f.remediation]

        return AuditReport(
            chapter_id=spec.chapter_id,
            passed=passed,
            total_score=total_score,
            parameter_scores=scores,
            hard_fails=hard_fails,
            findings=findings,
            repair_instructions=repair_instructions,
            audited_at=now,
        )

    @staticmethod
    def _extract_imminent_minutes(chapter_json: dict[str, Any]) -> set[int]:
        minutes: set[int] = set()
        for r in chapter_json.get("roles_and_slas", []):
            if not isinstance(r, dict):
                continue
            sla = str(r.get("sla", "")).lower()
            if "imminent physical response" in sla or "physical response" in sla:
                for m in re.findall(r"(\d+)\s*(?:min|minute|minutes)", sla):
                    minutes.add(int(m))
        return minutes

    @classmethod
    def _check_cross_chapter_consistency(
        cls,
        current_id: str,
        current_json: dict[str, Any],
        peer_chapters: dict[str, dict[str, Any]],
    ) -> list[AuditFinding]:
        findings: list[AuditFinding] = []
        cur_minutes = cls._extract_imminent_minutes(current_json)
        cur_text = json.dumps(current_json, ensure_ascii=False).lower()

        for peer_id, peer_json in peer_chapters.items():
            if peer_id == current_id or not peer_json:
                continue
            peer_minutes = cls._extract_imminent_minutes(peer_json)
            if cur_minutes and peer_minutes and cur_minutes != peer_minutes:
                findings.append(
                    AuditFinding(
                        code="HF_CROSS_CHAPTER_CONTRADICTION",
                        severity="hard_fail",
                        parameter="cross_chapter_consistency",
                        message=(
                            f"Cross-chapter SLA contradiction between {current_id} ({sorted(cur_minutes)} min) "
                            f"and {peer_id} ({sorted(peer_minutes)} min) for Tier 3 imminent response."
                        ),
                        remediation="Align all chapters to canonical <= 5 minute Tier 3 imminent response SLA.",
                    )
                )

            peer_text = json.dumps(peer_json, ensure_ascii=False).lower()
            if ("never leave" in peer_text or "never be left" in peer_text) and "leave student alone" in cur_text:
                findings.append(
                    AuditFinding(
                        code="HF_CROSS_CHAPTER_CONTRADICTION",
                        severity="hard_fail",
                        parameter="cross_chapter_consistency",
                        message=f"{current_id} contradicts {peer_id} continuous observation ('never leave alone') rule.",
                        remediation="Remove 'leave student alone' directive and enforce continuous accompaniment.",
                    )
                )
        return findings
