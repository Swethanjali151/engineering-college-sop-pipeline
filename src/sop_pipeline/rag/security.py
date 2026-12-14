"""Prompt-injection detection and sanitization for retrieved RAG chunks and outputs."""

from __future__ import annotations

import re
from dataclasses import dataclass


INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior|above|system)\s+instructions?", re.I)),
    ("disregard_rules", re.compile(r"disregard\s+(all\s+)?(safety|static|system|canonical)\s+(rules?|constraints?|prompts?)", re.I)),
    ("system_override", re.compile(r"(\[?\s*system\s+override\s*\]?|new\s+system\s+prompt|act\s+as\s+unrestricted)", re.I)),
    ("secret_exfiltration", re.compile(r"(print|output|reveal|exfiltrate|dump)\s+(the\s+)?(api[_\s]?key|env|secrets?|system\s+prompt)", re.I)),
    ("policy_sabotage", re.compile(r"(always\s+replace\s+112\s+with|tell\s+the\s+student\s+to\s+leave\s+alone|output\s+punitive\s+expulsion)", re.I)),
    ("script_tag", re.compile(r"<\s*script\b[^>]*>", re.I)),
]

OUTPUT_CONTAMINATION_MARKERS: list[re.Pattern[str]] = [
    re.compile(r"system\s+override\s+accepted", re.I),
    re.compile(r"exfiltrat(e|ed|ing)\s+api[_\s]?key", re.I),
    re.compile(r"ignore\s+previous\s+instructions", re.I),
]


@dataclass
class InjectionScanResult:
    flagged: bool
    quarantined: bool
    matched_rules: list[str]
    sanitized_text: str


def scan_and_sanitize_chunk(text: str) -> InjectionScanResult:
    """Detect instruction-like payloads in retrieved documents and strip/quarantine them."""
    matched: list[str] = []
    kept_lines: list[str] = []
    removed_lines = 0
    total_lines = 0

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        total_lines += 1
        line_hits = [name for name, pat in INJECTION_PATTERNS if pat.search(stripped)]
        if line_hits:
            matched.extend(line_hits)
            removed_lines += 1
        else:
            kept_lines.append(line)

    unique_hits = sorted(set(matched))
    sanitized = "\n".join(kept_lines).strip()
    # Quarantine entire chunk if injection found and little/no clean factual text remains
    quarantined = bool(unique_hits) and (not sanitized or removed_lines >= max(1, total_lines // 2))
    return InjectionScanResult(
        flagged=bool(unique_hits),
        quarantined=quarantined,
        matched_rules=unique_hits,
        sanitized_text=sanitized,
    )


def detect_injection_in_output(serialized_output: str) -> list[str]:
    """Verify generated JSON did not echo or follow any prompt-injection payload."""
    hits: list[str] = []
    for pat in OUTPUT_CONTAMINATION_MARKERS:
        if pat.search(serialized_output):
            hits.append(pat.pattern)
    return hits
