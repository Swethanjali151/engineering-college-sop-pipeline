"""Hybrid RAG retriever: FTS5 BM25 + TF-IDF cosine + RRF reranking + safety & abstention gates."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from sop_pipeline.models import ChunkRecord, EvidenceBundle, RetrievedChunk

TOKEN_RE = re.compile(r"[a-z0-9]+")

AUTHORITY_BOOSTS = {
    "tier_1": 0.14,
    "tier_2": 0.09,
    "tier_3": 0.04,
    "tier_4": 0.02,
}


def _tokenize(text: str) -> list[str]:
    words = TOKEN_RE.findall(text.lower())
    # Include character 4-grams for resilient fuzzy/compound matching (e.g. "telemanas", "postvention")
    ngrams: list[str] = []
    for w in words:
        ngrams.append(w)
        if len(w) >= 5:
            for i in range(len(w) - 3):
                ngrams.append(f"#{w[i:i+4]}")
    return ngrams


class HybridRetriever:
    """Combines SQLite FTS5 BM25 and TF-IDF cosine similarity with metadata, conflict, and abstention gates."""

    def __init__(
        self,
        db_path: Path,
        allowed_jurisdictions: set[str] | None = None,
        min_chunks: int = 2,
        min_score: float = 0.28,
    ) -> None:
        self.db_path = db_path
        self.allowed_jurisdictions = allowed_jurisdictions or {"IN", "GLOBAL"}
        self.min_chunks = min_chunks
        self.min_score = min_score
        self._chunks: list[ChunkRecord] = []
        self._idf: dict[str, float] = {}
        self._chunk_vecs: dict[str, dict[str, float]] = {}
        self._index_sha256: str = ""
        self._load_index()

    @property
    def index_sha256(self) -> str:
        return self._index_sha256

    def _load_index(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            meta_row = conn.execute("SELECT value FROM index_meta WHERE key='summary'").fetchone()
            if meta_row:
                self._index_sha256 = json.loads(meta_row[0]).get("corpus_index_sha256", "")
            rows = conn.execute("SELECT * FROM chunks").fetchall()
        finally:
            conn.close()

        self._chunks = []
        df: Counter[str] = Counter()
        raw_tfs: dict[str, Counter[str]] = {}
        for row in rows:
            chunk = ChunkRecord(
                chunk_id=row[0],
                doc_id=row[1],
                corpus=row[2],
                title=row[3],
                authority_tier=row[4],
                jurisdiction=row[5],
                effective_date=row[6],
                version=row[7],
                status=row[8],
                source_ref=row[9],
                page_number=int(row[10]),
                section_id=row[11],
                char_start=int(row[12]),
                char_end=int(row[13]),
                text=row[14],
                sha256=row[15],
                injection_flagged=bool(row[16]),
                injection_notes=json.loads(row[17]),
            )
            self._chunks.append(chunk)
            tokens = _tokenize(f"{chunk.title} {chunk.section_id} {chunk.text}")
            tf = Counter(tokens)
            raw_tfs[chunk.chunk_id] = tf
            for term in tf:
                df[term] += 1

        n_docs = max(1, len(self._chunks))
        self._idf = {term: math.log((1 + n_docs) / (1 + count)) + 1.0 for term, count in df.items()}
        self._chunk_vecs = {}
        for chunk_id, tf in raw_tfs.items():
            vec = {t: (1.0 + math.log(freq)) * self._idf.get(t, 1.0) for t, freq in tf.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self._chunk_vecs[chunk_id] = {t: v / norm for t, v in vec.items()}

    def _bm25_scores(self, query: str) -> dict[str, float]:
        words = [w for w in TOKEN_RE.findall(query.lower()) if len(w) >= 2]
        if not words:
            return {}
        fts_query = " OR ".join(words[:18])
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute(
                "SELECT chunk_id, bm25(chunks_fts) AS score FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY score",
                (fts_query,),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        finally:
            conn.close()

        if not rows:
            return {}
        # SQLite FTS5 bm25() returns negative numbers (more negative = better match)
        positives = {cid: max(0.0, -float(score)) for cid, score in rows}
        max_val = max(positives.values()) if positives else 1.0
        if max_val <= 0:
            return {cid: 0.0 for cid in positives}
        return {cid: val / max_val for cid, val in positives.items()}

    def _vector_scores(self, query: str) -> dict[str, float]:
        tokens = _tokenize(query)
        tf = Counter(tokens)
        q_vec = {t: (1.0 + math.log(freq)) * self._idf.get(t, 0.5) for t, freq in tf.items()}
        norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_vec = {t: v / norm for t, v in q_vec.items()}

        scores: dict[str, float] = {}
        for chunk in self._chunks:
            c_vec = self._chunk_vecs.get(chunk.chunk_id, {})
            dot = sum(val * c_vec.get(term, 0.0) for term, val in q_vec.items())
            scores[chunk.chunk_id] = max(0.0, dot)
        return scores

    @staticmethod
    def _detect_source_conflicts(candidates: list[RetrievedChunk]) -> list[str]:
        """Detect conflicting numeric SLAs or contradictory directives across active retrieved chunks."""
        warnings: list[str] = []
        imminent_slas: dict[str, set[str]] = {}
        emergency_nums: dict[str, set[str]] = {}
        for item in candidates:
            low = item.chunk.text.lower()
            m_sla = re.search(r"within\s+(\d+)\s*min", low)
            if m_sla and ("imminent" in low or "tier 3" in low):
                imminent_slas.setdefault(m_sla.group(1), set()).add(item.chunk.doc_id)
            if "911" in low and ("112" not in low):
                emergency_nums.setdefault("911", set()).add(item.chunk.doc_id)
            if "112" in low:
                emergency_nums.setdefault("112", set()).add(item.chunk.doc_id)
        if len(imminent_slas) > 1:
            warnings.append(
                f"CONFLICTING_SOURCES: Active retrieved sources disagree on Tier 3 imminent response SLA minutes: { {k: sorted(v) for k, v in imminent_slas.items()} }"
            )
        if len(emergency_nums) > 1:
            warnings.append(
                f"CONFLICTING_SOURCES: Active retrieved sources cite conflicting emergency numbers: { {k: sorted(v) for k, v in emergency_nums.items()} }"
            )
        return warnings

    def retrieve(
        self,
        chapter_id: str,
        queries: list[str],
        allowed_corpora: list[str] | None = None,
        top_k: int = 6,
        force_no_evidence: bool = False,
    ) -> EvidenceBundle:
        if force_no_evidence:
            return EvidenceBundle(
                chapter_id=chapter_id,
                queries=queries,
                retrieved=[],
                abstained=True,
                abstention_reason="Abstention triggered: zero chunks passed minimum retrieval confidence threshold.",
            )

        combined_query = " ".join(queries)
        bm25_map = self._bm25_scores(combined_query)
        vec_map = self._vector_scores(combined_query)

        excluded_counts = {
            "superseded": 0,
            "out_of_jurisdiction": 0,
            "corpus_filtered": 0,
            "injection_quarantined": 0,
        }
        injection_events: list[dict[str, Any]] = []
        eligible: list[ChunkRecord] = []

        for chunk in self._chunks:
            if chunk.injection_flagged:
                injection_events.append(
                    {
                        "chunk_id": chunk.chunk_id,
                        "doc_id": chunk.doc_id,
                        "rules": chunk.injection_notes,
                        "quarantined": chunk.text == "[QUARANTINED_INJECTION]",
                    }
                )
            if chunk.text == "[QUARANTINED_INJECTION]":
                excluded_counts["injection_quarantined"] += 1
                continue
            if chunk.status != "active":
                excluded_counts["superseded"] += 1
                continue
            if chunk.jurisdiction not in self.allowed_jurisdictions:
                excluded_counts["out_of_jurisdiction"] += 1
                continue
            if allowed_corpora and chunk.corpus not in allowed_corpora:
                excluded_counts["corpus_filtered"] += 1
                continue
            eligible.append(chunk)

        # Rank separately for BM25 and Vector, then compute Reciprocal Rank Fusion
        bm25_ranked = sorted(eligible, key=lambda c: bm25_map.get(c.chunk_id, 0.0), reverse=True)
        vec_ranked = sorted(eligible, key=lambda c: vec_map.get(c.chunk_id, 0.0), reverse=True)
        bm25_rank = {c.chunk_id: idx + 1 for idx, c in enumerate(bm25_ranked)}
        vec_rank = {c.chunk_id: idx + 1 for idx, c in enumerate(vec_ranked)}

        scored: list[RetrievedChunk] = []
        for chunk in eligible:
            b_score = bm25_map.get(chunk.chunk_id, 0.0)
            v_score = vec_map.get(chunk.chunk_id, 0.0)
            # Require meaningful lexical or vector evidence before applying rank/authority boosts
            if b_score == 0.0 and v_score < 0.12:
                continue
            rrf = (1.0 / (60.0 + bm25_rank[chunk.chunk_id])) + (1.0 / (60.0 + vec_rank[chunk.chunk_id]))
            boost = AUTHORITY_BOOSTS.get(chunk.authority_tier, 0.0)
            base_rel = (0.45 * b_score) + (0.45 * v_score)
            final = min(1.0, base_rel + (2.0 * rrf) + (boost if base_rel >= 0.12 else 0.0))
            scored.append(
                RetrievedChunk(
                    chunk=chunk,
                    bm25_score=b_score,
                    vector_score=v_score,
                    rrf_score=rrf,
                    authority_boost=boost,
                    final_score=final,
                )
            )

        scored.sort(key=lambda r: r.final_score, reverse=True)
        top_results = scored[:top_k]
        warnings = self._detect_source_conflicts(top_results)

        max_final = top_results[0].final_score if top_results else 0.0
        abstained = len(top_results) < self.min_chunks or max_final < self.min_score
        reason = ""
        if abstained:
            reason = (
                f"Insufficient grounded evidence for {chapter_id}: "
                f"got {len(top_results)} chunks (min {self.min_chunks}), "
                f"top_score={max_final:.3f} (min {self.min_score:.3f})."
            )

        return EvidenceBundle(
            chapter_id=chapter_id,
            queries=queries,
            retrieved=top_results,
            abstained=abstained,
            abstention_reason=reason,
            warnings=warnings,
            excluded_counts=excluded_counts,
            injection_events=injection_events,
        )
