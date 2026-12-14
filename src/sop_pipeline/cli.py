"""Command-line interface for the Engineering College Mental Wellness Crisis SOP pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from sop_pipeline.config import PipelineConfig
from sop_pipeline.pipeline import SOPPipelineRunner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sop-pipeline",
        description="Engineering College Mental Wellness Crisis Response SOP Production Pipeline",
    )
    parser.add_argument(
        "--mode",
        choices=["generate", "audit", "both"],
        default="both",
        help="Execution mode: generate, audit, or both (default: both).",
    )
    parser.add_argument("--run-id", default="default-run", help="Run identifier under output directory.")
    parser.add_argument("--resume", action="store_true", help="Resume an interrupted or partial run.")
    parser.add_argument(
        "--allow-stale-resume",
        action="store_true",
        help="Invalidate stale checkpoint chapters when input hashes changed instead of aborting.",
    )
    parser.add_argument(
        "--repair",
        default="",
        help="Comma-separated chapter IDs to repair/re-audit (e.g. CH03,CH06).",
    )
    parser.add_argument(
        "--chapters",
        default="",
        help="Comma-separated subset of chapter IDs to process (default: all).",
    )
    parser.add_argument("--provider", choices=["mock", "openai", "gemini"], default=None)
    parser.add_argument("--generator-model", default=None)
    parser.add_argument("--auditor-model", default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--corpus-dir", type=Path, default=None)
    parser.add_argument("--static-registry", type=Path, default=None)
    parser.add_argument("--chapter-plan", type=Path, default=None)
    parser.add_argument("--campus-profile", type=Path, default=None)
    parser.add_argument(
        "--batch-profiles",
        default="",
        help="Comma-separated campus profile JSON paths for multi-SOP batch continuation.",
    )
    parser.add_argument("--max-retries", type=int, default=None)
    parser.add_argument("--rag-top-k", type=int, default=None)
    parser.add_argument("--rag-min-chunks", type=int, default=None)
    parser.add_argument("--rag-min-score", type=float, default=None)
    parser.add_argument("--publish-min-score", type=float, default=None)
    parser.add_argument("--expected-static-version", default="")
    parser.add_argument(
        "--fault-profile",
        default="none",
        help="Fault-injection profile for testing (none, malformed_json, unresolved_placeholder, unsupported_claim, rag_no_evidence, static_conflict, provider_timeout, cross_chapter_contradiction, injection_leak).",
    )
    parser.add_argument("--env-file", type=Path, default=Path(".env"), help="Optional .env file path.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cli_overrides = {
        "mode": args.mode,
        "run_id": args.run_id,
        "resume": args.resume,
        "allow_stale_resume": args.allow_stale_resume,
        "repair_chapters": [c.strip() for c in args.repair.split(",") if c.strip()] or None,
        "target_chapters": [c.strip() for c in args.chapters.split(",") if c.strip()] or None,
        "provider": args.provider,
        "generator_model": args.generator_model,
        "auditor_model": args.auditor_model,
        "output_dir": args.output_dir,
        "corpus_dir": args.corpus_dir,
        "static_registry_path": args.static_registry,
        "chapter_plan_path": args.chapter_plan,
        "campus_profile_path": args.campus_profile,
        "batch_profiles": [Path(p.strip()) for p in args.batch_profiles.split(",") if p.strip()] or None,
        "max_retries": args.max_retries,
        "rag_top_k": args.rag_top_k,
        "rag_min_chunks": args.rag_min_chunks,
        "rag_min_score": args.rag_min_score,
        "publish_min_score": args.publish_min_score,
        "expected_static_version": args.expected_static_version,
        "fault_profile": args.fault_profile,
    }

    cfg = PipelineConfig.resolve(cli_overrides=cli_overrides, dotenv_path=args.env_file)
    runner = SOPPipelineRunner(cfg)
    result = runner.run()
    print(json.dumps(result.to_dict(), indent=2))
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
