"""Corpus ingestion with page/section provenance, SHA-256 versioning, and SQLite FTS5 index."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from sop_pipeline.models import ChunkRecord
from sop_pipeline.rag.security import scan_and_sanitize_chunk

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)
SECTION_MARKER_RE = re.compile(r"\[PAGE\s+(\d+)\]\s*\[([A-Za-z0-9_-]+)\]")


def parse_corpus_document(path: Path) -> tuple[dict[str, str], list[ChunkRecord]]:
    """Parse structured frontmatter and [PAGE N] [SEC-ID] sections into provenance-rich chunks."""
    raw = path.read_text(encoding="utf-8")
    match = FRONTMATTER_RE.match(raw)
    if not match:
        raise ValueError(f"Corpus file {path} missing YAML-style '---' metadata header.")

    header_block, body = match.group(1), match.group(2)
    meta: dict[str, str] = {}
    for line in header_block.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()

    required_meta = ("doc_id", "corpus", "title", "authority_tier", "jurisdiction", "version", "status")
    for key in required_meta:
        if not meta.get(key):
            raise ValueError(f"Corpus file {path} missing required metadata field '{key}'.")

    # Exclude raw unvetted/draft documents at ingestion time
    if meta.get("status") == "draft" or meta.get("excluded", "").lower() == "true":
        return meta, []

    markers = list(SECTION_MARKER_RE.finditer(body))
    chunks: list[ChunkRecord] = []
    if not markers:
        text = body.strip()
        if text:
            scan = scan_and_sanitize_chunk(text)
            clean_text = "" if scan.quarantined else scan.sanitized_text
            digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()
            chunks.append(
                ChunkRecord(
                    chunk_id=f"{meta['doc_id']}::P1::SEC-DEFAULT",
                    doc_id=meta["doc_id"],
                    corpus=meta["corpus"],
                    title=meta["title"],
                    authority_tier=meta["authority_tier"],
                    jurisdiction=meta["jurisdiction"],
                    effective_date=meta.get("effective_date", ""),
                    version=meta["version"],
                    status=meta["status"],
                    source_ref=meta.get("source_ref", str(path)),
                    page_number=1,
                    section_id="SEC-DEFAULT",
                    char_start=0,
                    char_end=len(body),
                    text=clean_text,
                    sha256=digest,
                    injection_flagged=scan.flagged,
                    injection_notes=scan.matched_rules,
                )
            )
        return meta, chunks

    for idx, marker in enumerate(markers):
        page_num = int(marker.group(1))
        section_id = marker.group(2)
        start = marker.end()
        end = markers[idx + 1].start() if idx + 1 < len(markers) else len(body)
        raw_section = body[start:end].strip()
        if not raw_section:
            continue
        scan = scan_and_sanitize_chunk(raw_section)
        clean_text = "[QUARANTINED_INJECTION]" if scan.quarantined else scan.sanitized_text
        digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()
        chunks.append(
            ChunkRecord(
                chunk_id=f"{meta['doc_id']}::P{page_num}::{section_id}",
                doc_id=meta["doc_id"],
                corpus=meta["corpus"],
                title=meta["title"],
                authority_tier=meta["authority_tier"],
                jurisdiction=meta["jurisdiction"],
                effective_date=meta.get("effective_date", ""),
                version=meta["version"],
                status=meta["status"],
                source_ref=meta.get("source_ref", str(path)),
                page_number=page_num,
                section_id=section_id,
                char_start=start,
                char_end=end,
                text=clean_text,
                sha256=digest,
                injection_flagged=scan.flagged,
                injection_notes=scan.matched_rules,
            )
        )
    return meta, chunks


class CorpusIngestor:
    """Builds and versions a SQLite + FTS5 knowledge base from the 4 SOP corpora."""

    def __init__(self, corpus_dir: Path, db_path: Path) -> None:
        self.corpus_dir = corpus_dir
        self.db_path = db_path

    def ingest(self) -> dict[str, Any]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.db_path.exists():
            self.db_path.unlink()

        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute(
                """
                CREATE TABLE chunks (
                    chunk_id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    corpus TEXT NOT NULL,
                    title TEXT NOT NULL,
                    authority_tier TEXT NOT NULL,
                    jurisdiction TEXT NOT NULL,
                    effective_date TEXT NOT NULL,
                    version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    page_number INTEGER NOT NULL,
                    section_id TEXT NOT NULL,
                    char_start INTEGER NOT NULL,
                    char_end INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    injection_flagged INTEGER NOT NULL,
                    injection_notes TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    doc_id,
                    title,
                    section_id,
                    text
                )
                """
            )
            conn.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

            all_chunks: list[ChunkRecord] = []
            doc_versions: dict[str, str] = {}
            excluded_drafts = 0

            for md_file in sorted(self.corpus_dir.rglob("*.md")):
                meta, chunks = parse_corpus_document(md_file)
                if not chunks and meta.get("status") == "draft":
                    excluded_drafts += 1
                    continue
                doc_versions[meta["doc_id"]] = meta["version"]
                all_chunks.extend(chunks)

            for chunk in all_chunks:
                conn.execute(
                    """
                    INSERT INTO chunks VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        chunk.chunk_id,
                        chunk.doc_id,
                        chunk.corpus,
                        chunk.title,
                        chunk.authority_tier,
                        chunk.jurisdiction,
                        chunk.effective_date,
                        chunk.version,
                        chunk.status,
                        chunk.source_ref,
                        chunk.page_number,
                        chunk.section_id,
                        chunk.char_start,
                        chunk.char_end,
                        chunk.text,
                        chunk.sha256,
                        1 if chunk.injection_flagged else 0,
                        json.dumps(chunk.injection_notes),
                    ),
                )
                if chunk.text != "[QUARANTINED_INJECTION]":
                    conn.execute(
                        "INSERT INTO chunks_fts (chunk_id, doc_id, title, section_id, text) VALUES (?, ?, ?, ?, ?)",
                        (chunk.chunk_id, chunk.doc_id, chunk.title, chunk.section_id, chunk.text),
                    )

            index_digest = hashlib.sha256(
                json.dumps(
                    [(c.chunk_id, c.version, c.status, c.sha256) for c in all_chunks],
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()

            summary = {
                "corpus_index_sha256": index_digest,
                "total_chunks": len(all_chunks),
                "doc_versions": doc_versions,
                "excluded_drafts": excluded_drafts,
            }
            conn.execute("INSERT INTO index_meta VALUES (?, ?)", ("summary", json.dumps(summary)))
            conn.commit()
            return summary
        finally:
            conn.close()
