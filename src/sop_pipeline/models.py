"""Core data models, state enums, and exit codes for the SOP pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ChapterStatus(str, Enum):
    PENDING = "PENDING"
    RESEARCHED = "RESEARCHED"
    ABSTAINED = "ABSTAINED"
    GENERATED = "GENERATED"
    AUDITED_PASS = "AUDITED_PASS"
    AUDITED_FAIL = "AUDITED_FAIL"
    FAILED_PERMANENT = "FAILED_PERMANENT"


class RunStatus(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    PARTIAL_BLOCKED = "PARTIAL_BLOCKED"
    FAILED = "FAILED"


class ExitCode:
    SUCCESS = 0
    GENERAL_ERROR = 1
    AUDIT_OR_PUBLICATION_FAILED = 2
    RAG_ABSTENTION_FAILURE = 3
    PROVIDER_FAILURE = 4
    INTEGRITY_OR_STALE_CHECKPOINT = 5


HARD_FAIL_CODES = {
    "HF_MALFORMED_OUTPUT",
    "HF_UNRESOLVED_PLACEHOLDER",
    "HF_UNSUPPORTED_CLAIM",
    "HF_STATIC_CONFLICT",
    "HF_LOW_EVIDENCE_ABSTENTION",
    "HF_CROSS_CHAPTER_CONTRADICTION",
    "HF_INJECTION_CONTAMINATION",
}


@dataclass(frozen=True)
class ChapterSpec:
    chapter_id: str
    sequence: int
    title: str
    objective: str
    dependencies: list[str]
    required_corpora: list[str]
    key_topics: list[str]
    max_output_tokens: int = 2000

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChapterSpec":
        return cls(
            chapter_id=str(data["chapter_id"]),
            sequence=int(data["sequence"]),
            title=str(data["title"]),
            objective=str(data["objective"]),
            dependencies=list(data.get("dependencies", [])),
            required_corpora=list(data.get("required_corpora", [])),
            key_topics=list(data.get("key_topics", [])),
            max_output_tokens=int(data.get("max_output_tokens", 2000)),
        )


@dataclass
class ChunkRecord:
    chunk_id: str
    doc_id: str
    corpus: str
    title: str
    authority_tier: str
    jurisdiction: str
    effective_date: str
    version: str
    status: str
    source_ref: str
    page_number: int
    section_id: str
    char_start: int
    char_end: int
    text: str
    sha256: str
    injection_flagged: bool = False
    injection_notes: list[str] = field(default_factory=list)

    def citation_tag(self) -> str:
        return f"[{self.doc_id}:{self.section_id}]"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RetrievedChunk:
    chunk: ChunkRecord
    bm25_score: float
    vector_score: float
    rrf_score: float
    authority_boost: float
    final_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk": self.chunk.to_dict(),
            "bm25_score": round(self.bm25_score, 4),
            "vector_score": round(self.vector_score, 4),
            "rrf_score": round(self.rrf_score, 4),
            "authority_boost": round(self.authority_boost, 4),
            "final_score": round(self.final_score, 4),
        }


@dataclass
class EvidenceBundle:
    chapter_id: str
    queries: list[str]
    retrieved: list[RetrievedChunk]
    abstained: bool
    abstention_reason: str = ""
    warnings: list[str] = field(default_factory=list)
    excluded_counts: dict[str, int] = field(default_factory=dict)
    injection_events: list[dict[str, Any]] = field(default_factory=list)

    def valid_citation_tags(self) -> set[str]:
        return {item.chunk.citation_tag() for item in self.retrieved}

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "queries": self.queries,
            "retrieved": [r.to_dict() for r in self.retrieved],
            "abstained": self.abstained,
            "abstention_reason": self.abstention_reason,
            "warnings": self.warnings,
            "excluded_counts": self.excluded_counts,
            "injection_events": self.injection_events,
        }


@dataclass
class AuditFinding:
    code: str
    severity: str  # hard_fail | warning | info
    parameter: str
    message: str
    remediation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AuditReport:
    chapter_id: str
    passed: bool
    total_score: float
    parameter_scores: dict[str, float]
    hard_fails: list[str]
    findings: list[AuditFinding]
    repair_instructions: list[str]
    audited_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "passed": self.passed,
            "total_score": round(self.total_score, 2),
            "parameter_scores": self.parameter_scores,
            "hard_fails": self.hard_fails,
            "findings": [f.to_dict() for f in self.findings],
            "repair_instructions": self.repair_instructions,
            "audited_at": self.audited_at,
        }


@dataclass
class ChapterArtifact:
    chapter_id: str
    status: str
    input_hash: str
    content: dict[str, Any] | None = None
    evidence: dict[str, Any] | None = None
    audit: dict[str, Any] | None = None
    attempts: int = 0
    error: str = ""
    token_usage: dict[str, int] = field(default_factory=dict)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChapterArtifact":
        return cls(
            chapter_id=data["chapter_id"],
            status=data["status"],
            input_hash=data.get("input_hash", ""),
            content=data.get("content"),
            evidence=data.get("evidence"),
            audit=data.get("audit"),
            attempts=int(data.get("attempts", 0)),
            error=data.get("error", ""),
            token_usage=dict(data.get("token_usage", {})),
            updated_at=data.get("updated_at", ""),
        )
