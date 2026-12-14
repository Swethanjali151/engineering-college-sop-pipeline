"""Configuration loader enforcing precedence: CLI > env/.env > config defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def load_dotenv_file(dotenv_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file without overriding real process env."""
    loaded: dict[str, str] = {}
    if not dotenv_path.exists():
        return loaded
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            loaded[key] = value
    return loaded


@dataclass
class PipelineConfig:
    mode: str = "both"  # generate | audit | both
    run_id: str = "default-run"
    resume: bool = False
    repair_chapters: list[str] | None = None
    target_chapters: list[str] | None = None
    provider: str = "mock"
    generator_model: str = "mock-sop-generator-v1"
    auditor_model: str = "mock-sop-auditor-v1"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_api_key: str = ""
    output_dir: Path = Path("runs")
    corpus_dir: Path = Path("corpora")
    static_registry_path: Path = Path("config/static_registry.json")
    chapter_plan_path: Path = Path("config/chapter_plan.json")
    campus_profile_path: Path = Path("config/campus_profile.json")
    batch_profiles: list[Path] | None = None
    max_context_tokens: int = 8192
    context_cushion_ratio: float = 0.15
    max_output_tokens: int = 2200
    max_retries: int = 2
    rag_top_k: int = 6
    rag_min_chunks: int = 2
    rag_min_score: float = 0.28
    publish_min_score: float = 75.0
    timeout_seconds: int = 30
    fault_profile: str = "none"
    allow_stale_resume: bool = False
    expected_static_version: str = ""

    @classmethod
    def resolve(
        cls,
        cli_overrides: dict[str, Any] | None = None,
        dotenv_path: Path | None = None,
    ) -> "PipelineConfig":
        """Resolve config with strict precedence: CLI flags > OS env > .env > defaults."""
        dotenv_vars = load_dotenv_file(dotenv_path or Path(".env"))

        def pick_env(name: str, default: str) -> str:
            if name in os.environ and os.environ[name] != "":
                return os.environ[name]
            if name in dotenv_vars and dotenv_vars[name] != "":
                return dotenv_vars[name]
            return default

        cfg = cls(
            provider=pick_env("SOP_LLM_PROVIDER", "mock"),
            generator_model=pick_env("SOP_MODEL_GENERATOR", "mock-sop-generator-v1"),
            auditor_model=pick_env("SOP_MODEL_AUDITOR", "mock-sop-auditor-v1"),
            openai_api_key=pick_env("OPENAI_API_KEY", ""),
            openai_base_url=pick_env("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            gemini_api_key=pick_env("GEMINI_API_KEY", ""),
            output_dir=Path(pick_env("SOP_OUTPUT_DIR", "runs")),
            corpus_dir=Path(pick_env("SOP_CORPUS_DIR", "corpora")),
            static_registry_path=Path(pick_env("SOP_STATIC_REGISTRY", "config/static_registry.json")),
            chapter_plan_path=Path(pick_env("SOP_CHAPTER_PLAN", "config/chapter_plan.json")),
            campus_profile_path=Path(pick_env("SOP_CAMPUS_PROFILE", "config/campus_profile.json")),
            max_context_tokens=int(pick_env("SOP_MAX_CONTEXT_TOKENS", "8192")),
            context_cushion_ratio=float(pick_env("SOP_CONTEXT_CUSHION_RATIO", "0.15")),
            max_output_tokens=int(pick_env("SOP_MAX_OUTPUT_TOKENS", "2200")),
            max_retries=int(pick_env("SOP_MAX_RETRIES", "2")),
            rag_top_k=int(pick_env("SOP_RAG_TOP_K", "6")),
            rag_min_chunks=int(pick_env("SOP_RAG_MIN_CHUNKS", "2")),
            rag_min_score=float(pick_env("SOP_RAG_MIN_SCORE", "0.28")),
            publish_min_score=float(pick_env("SOP_PUBLISH_MIN_SCORE", "75.0")),
            timeout_seconds=int(pick_env("SOP_TIMEOUT_SECONDS", "30")),
        )

        if cli_overrides:
            for field_name, value in cli_overrides.items():
                if value is not None and hasattr(cfg, field_name):
                    setattr(cfg, field_name, value)
        return cfg
