"""ResearcherAgent: deterministic query construction and gated hybrid RAG retrieval."""

from __future__ import annotations

from sop_pipeline.models import ChapterSpec, EvidenceBundle
from sop_pipeline.rag.retriever import HybridRetriever


class ResearcherAgent:
    """Constructs chapter-specific retrieval queries and enforces RAG abstention gates."""

    def __init__(self, retriever: HybridRetriever, top_k: int = 6) -> None:
        self.retriever = retriever
        self.top_k = top_k

    @staticmethod
    def build_queries(spec: ChapterSpec) -> list[str]:
        return [
            f"{spec.title} {spec.objective}",
            " ".join(spec.key_topics),
        ]

    def research(self, spec: ChapterSpec, force_no_evidence: bool = False) -> EvidenceBundle:
        queries = self.build_queries(spec)
        return self.retriever.retrieve(
            chapter_id=spec.chapter_id,
            queries=queries,
            allowed_corpora=spec.required_corpora,
            top_k=self.top_k,
            force_no_evidence=force_no_evidence,
        )
