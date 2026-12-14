"""Context-window budgeting, dynamic output cap, and truncation detection."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TokenBudget:
    max_context_tokens: int
    prompt_tokens: int
    cushion_tokens: int
    available_output_tokens: int
    capped_output_tokens: int

    @property
    def fits(self) -> bool:
        return self.capped_output_tokens >= 256


class ContextBudgeter:
    """Estimates token budgets and detects truncated model outputs."""

    def __init__(
        self,
        max_context_tokens: int = 8192,
        cushion_ratio: float = 0.15,
        default_max_output: int = 2200,
    ) -> None:
        self.max_context_tokens = max_context_tokens
        self.cushion_ratio = cushion_ratio
        self.default_max_output = default_max_output

    @staticmethod
    def estimate_tokens(text: str) -> int:
        if not text:
            return 0
        # Conservative ~3.6 chars/token approximation safe across English/JSON
        return max(1, math.ceil(len(text) / 3.6))

    def compute_budget(self, prompt_text: str, desired_output_tokens: int | None = None) -> TokenBudget:
        prompt_tokens = self.estimate_tokens(prompt_text)
        cushion_tokens = math.ceil(self.max_context_tokens * self.cushion_ratio)
        available = self.max_context_tokens - prompt_tokens - cushion_tokens
        target_cap = desired_output_tokens or self.default_max_output
        capped = max(0, min(target_cap, available))
        return TokenBudget(
            max_context_tokens=self.max_context_tokens,
            prompt_tokens=prompt_tokens,
            cushion_tokens=cushion_tokens,
            available_output_tokens=available,
            capped_output_tokens=capped,
        )

    def fit_prompt_with_evidence(
        self,
        header_prompt: str,
        evidence_blocks: list[str],
        desired_output_tokens: int,
    ) -> tuple[str, TokenBudget, int]:
        """Trim lowest-ranked evidence blocks if needed to protect cushion & output cap."""
        kept = list(evidence_blocks)
        while True:
            assembled = header_prompt + "\n" + "\n".join(kept)
            budget = self.compute_budget(assembled, desired_output_tokens)
            if budget.available_output_tokens >= min(desired_output_tokens, 800) or not kept:
                return assembled, budget, len(evidence_blocks) - len(kept)
            kept.pop()

    @staticmethod
    def detect_truncation(raw_text: str, finish_reason: str = "stop") -> tuple[bool, str]:
        """Detect truncated or malformed JSON response before acceptance."""
        if finish_reason == "length":
            return True, "Provider finish_reason='length' indicates output token truncation."
        stripped = raw_text.strip()
        if not stripped:
            return True, "Empty model response."
        if stripped.startswith("{") and not stripped.endswith("}"):
            return True, "JSON response lacks closing '}' (likely truncated)."
        try:
            parsed = json.loads(stripped)
            if not isinstance(parsed, dict):
                return True, "Expected top-level JSON object."
        except json.JSONDecodeError as exc:
            return True, f"Malformed JSON response: {exc.msg} at pos {exc.pos}"
        return False, ""
