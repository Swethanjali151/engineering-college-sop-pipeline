"""End-to-end SOP pipeline orchestrator with continuation, resume, targeted repair, and batch support."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sop_pipeline.agents import AuditorAgent, GeneratorAgent, PlannerAgent, PublisherAgent, ResearcherAgent
from sop_pipeline.checkpoint import CheckpointStore, StaleCheckpointError, atomic_write_json
from sop_pipeline.config import PipelineConfig
from sop_pipeline.context_budget import ContextBudgeter
from sop_pipeline.models import (
    ChapterArtifact,
    ChapterSpec,
    ChapterStatus,
    EvidenceBundle,
    ExitCode,
    RunStatus,
)
from sop_pipeline.providers import ProviderError, ProviderTimeoutError, build_provider
from sop_pipeline.rag import CorpusIngestor, HybridRetriever

logger = logging.getLogger("sop_pipeline")


@dataclass
class SOPRunResult:
    run_id: str
    status: str
    exit_code: int
    published: bool
    chapter_statuses: dict[str, str]
    output_dir: Path
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "exit_code": self.exit_code,
            "published": self.published,
            "chapter_statuses": self.chapter_statuses,
            "output_dir": str(self.output_dir),
            "error": self.error,
        }


class SOPPipelineRunner:
    """Executes generate, audit, both, resume, targeted repair, and multi-SOP batch workflows."""

    def __init__(self, config: PipelineConfig) -> None:
        self.config = config

    def run(self) -> SOPRunResult:
        if self.config.batch_profiles:
            return self._run_batch(self.config.batch_profiles)
        return self._run_single(self.config, self.config.run_id)

    def _run_batch(self, profiles: list[Path]) -> SOPRunResult:
        batch_dir = self.config.output_dir / self.config.run_id
        batch_dir.mkdir(parents=True, exist_ok=True)
        per_sop: list[dict[str, Any]] = []
        worst_exit = ExitCode.SUCCESS

        for idx, profile_path in enumerate(profiles, start=1):
            sub_run_id = f"{self.config.run_id}-sop{idx}-{profile_path.stem}"
            sub_cfg = PipelineConfig(**{**self.config.__dict__, "campus_profile_path": profile_path, "batch_profiles": None})
            # Inject fault on first SOP only if fault_profile ends with ':sop1'
            if ":" in self.config.fault_profile and self.config.fault_profile.endswith(":sop1"):
                base_fault = self.config.fault_profile.split(":", 1)[0]
                sub_cfg.fault_profile = base_fault if idx == 1 else "none"
            res = self._run_single(sub_cfg, sub_run_id)
            per_sop.append(res.to_dict())
            if res.exit_code != ExitCode.SUCCESS and worst_exit == ExitCode.SUCCESS:
                worst_exit = res.exit_code

        all_completed = all(item["status"] == RunStatus.COMPLETED.value for item in per_sop)
        any_completed = any(item["status"] == RunStatus.COMPLETED.value for item in per_sop)
        batch_status = (
            RunStatus.COMPLETED.value
            if all_completed
            else (RunStatus.PARTIAL_BLOCKED.value if any_completed else RunStatus.FAILED.value)
        )
        atomic_write_json(
            batch_dir / "batch_summary.json",
            {"batch_run_id": self.config.run_id, "status": batch_status, "sops": per_sop},
        )
        return SOPRunResult(
            run_id=self.config.run_id,
            status=batch_status,
            exit_code=worst_exit,
            published=all_completed,
            chapter_statuses={item["run_id"]: item["status"] for item in per_sop},
            output_dir=batch_dir,
        )

    def _run_single(self, cfg: PipelineConfig, run_id: str) -> SOPRunResult:
        run_dir = cfg.output_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        # 1. Plan & Validate Static/Dynamic Inputs
        try:
            planned = PlannerAgent.load_and_plan(
                static_registry_path=cfg.static_registry_path,
                chapter_plan_path=cfg.chapter_plan_path,
                campus_profile_path=cfg.campus_profile_path,
                expected_static_version=cfg.expected_static_version,
            )
        except Exception as exc:
            return SOPRunResult(
                run_id=run_id,
                status=RunStatus.FAILED.value,
                exit_code=ExitCode.INTEGRITY_OR_STALE_CHECKPOINT,
                published=False,
                chapter_statuses={},
                output_dir=run_dir,
                error=str(exc),
            )

        # 2. Ingest Corpora into SQLite FTS5 + Hybrid Index
        db_path = run_dir / "rag_index.sqlite"
        ingestor = CorpusIngestor(corpus_dir=cfg.corpus_dir, db_path=db_path)
        ingest_summary = ingestor.ingest()
        retriever = HybridRetriever(
            db_path=db_path,
            min_chunks=cfg.rag_min_chunks,
            min_score=cfg.rag_min_score,
        )

        global_hashes = {
            "static_sha256": planned.static_registry.sha256,
            "campus_sha256": planned.campus_sha256,
            "plan_sha256": planned.plan_sha256,
            "corpus_index_sha256": ingest_summary["corpus_index_sha256"],
        }

        chapter_ids = [s.chapter_id for s in planned.chapters]
        store = CheckpointStore(run_dir)
        try:
            manifest = store.initialize_or_validate(
                run_id=run_id,
                global_hashes=global_hashes,
                chapter_ids=chapter_ids,
                resume=cfg.resume or bool(cfg.repair_chapters) or cfg.mode == "audit",
                allow_stale_resume=cfg.allow_stale_resume,
            )
        except StaleCheckpointError as exc:
            return SOPRunResult(
                run_id=run_id,
                status=RunStatus.FAILED.value,
                exit_code=ExitCode.INTEGRITY_OR_STALE_CHECKPOINT,
                published=False,
                chapter_statuses={},
                output_dir=run_dir,
                error=str(exc),
            )

        provider = build_provider(
            provider_name=cfg.provider,
            model_name=cfg.generator_model,
            openai_api_key=cfg.openai_api_key,
            openai_base_url=cfg.openai_base_url,
            gemini_api_key=cfg.gemini_api_key,
            fault_profile=cfg.fault_profile,
            max_retries=cfg.max_retries,
        )
        budgeter = ContextBudgeter(
            max_context_tokens=cfg.max_context_tokens,
            cushion_ratio=cfg.context_cushion_ratio,
            default_max_output=cfg.max_output_tokens,
        )
        researcher = ResearcherAgent(retriever=retriever, top_k=cfg.rag_top_k)
        generator = GeneratorAgent(
            provider=provider,
            budgeter=budgeter,
            max_retries=cfg.max_retries,
            timeout_seconds=cfg.timeout_seconds,
        )
        auditor = AuditorAgent(min_pass_score=cfg.publish_min_score)

        target_set = set(cfg.target_chapters) if cfg.target_chapters else set(chapter_ids)
        repair_set = set(cfg.repair_chapters) if cfg.repair_chapters else set()

        artifacts: dict[str, ChapterArtifact] = {}
        for ch_id in chapter_ids:
            existing = store.load_chapter(ch_id)
            if existing is not None:
                artifacts[ch_id] = existing

        # Upstream summary helper
        def _upstream_summaries(spec: ChapterSpec) -> dict[str, str]:
            out: dict[str, str] = {}
            for dep in spec.dependencies:
                dep_art = artifacts.get(dep)
                if dep_art and dep_art.content and dep_art.content.get("summary"):
                    out[dep] = str(dep_art.content["summary"])
                else:
                    out[dep] = f"[Upstream {dep} unavailable; adhere to static_registry constraints]"
            return out

        def _input_hash(spec: ChapterSpec) -> str:
            up_hashes = {
                dep: artifacts[dep].input_hash if dep in artifacts else "missing"
                for dep in spec.dependencies
            }
            return store.compute_chapter_input_hash(
                chapter_spec_dict=spec.__dict__,
                global_hashes=global_hashes,
                upstream_hashes=up_hashes,
            )

        provider_failures = 0
        abstention_failures = 0

        # Stage: Generation (for mode 'generate' or 'both')
        if cfg.mode in ("generate", "both"):
            for spec in planned.chapters:
                if spec.chapter_id not in target_set:
                    continue
                if repair_set and spec.chapter_id not in repair_set:
                    continue

                expected_hash = _input_hash(spec)
                existing = artifacts.get(spec.chapter_id)

                # Idempotency check on resume (skip already passed or generated with matching hash)
                if cfg.resume and not repair_set and existing is not None and existing.input_hash == expected_hash:
                    if cfg.mode == "both" and existing.status == ChapterStatus.AUDITED_PASS.value:
                        continue
                    if cfg.mode == "generate" and existing.status in (
                        ChapterStatus.GENERATED.value,
                        ChapterStatus.AUDITED_PASS.value,
                    ):
                        continue

                # Force RAG abstention fault on CH04 if fault_profile == 'rag_no_evidence'
                force_no_ev = cfg.fault_profile == "rag_no_evidence" and spec.chapter_id == "CH04"
                evidence = researcher.research(spec, force_no_evidence=force_no_ev)

                if evidence.abstained:
                    abstention_failures += 1
                    art = ChapterArtifact(
                        chapter_id=spec.chapter_id,
                        status=ChapterStatus.ABSTAINED.value,
                        input_hash=expected_hash,
                        content=None,
                        evidence=evidence.to_dict(),
                        attempts=0,
                        error=evidence.abstention_reason,
                    )
                    artifacts[spec.chapter_id] = art
                    store.save_chapter(art, manifest)
                    continue

                repair_feedback = None
                if repair_set and existing and existing.audit:
                    repair_feedback = existing.audit.get("repair_instructions", [])

                try:
                    outcome = generator.generate(
                        spec=spec,
                        static_registry=planned.static_registry,
                        campus_profile=planned.campus_profile,
                        evidence=evidence,
                        upstream_summaries=_upstream_summaries(spec),
                        repair_feedback=repair_feedback,
                    )
                except (ProviderTimeoutError, ProviderError) as exc:
                    provider_failures += 1
                    art = ChapterArtifact(
                        chapter_id=spec.chapter_id,
                        status=ChapterStatus.FAILED_PERMANENT.value,
                        input_hash=expected_hash,
                        content=None,
                        evidence=evidence.to_dict(),
                        attempts=cfg.max_retries + 1,
                        error=f"Provider failure after retries: {exc}",
                    )
                    artifacts[spec.chapter_id] = art
                    store.save_chapter(art, manifest)
                    continue

                if not outcome.success:
                    art = ChapterArtifact(
                        chapter_id=spec.chapter_id,
                        status=ChapterStatus.FAILED_PERMANENT.value,
                        input_hash=expected_hash,
                        content=outcome.content,
                        evidence=evidence.to_dict(),
                        attempts=outcome.attempts,
                        error=f"{outcome.hard_fail_code}: {outcome.error}",
                        token_usage=outcome.token_usage or {},
                    )
                    artifacts[spec.chapter_id] = art
                    store.save_chapter(art, manifest)
                    continue

                art = ChapterArtifact(
                    chapter_id=spec.chapter_id,
                    status=ChapterStatus.GENERATED.value,
                    input_hash=expected_hash,
                    content=outcome.content,
                    evidence=evidence.to_dict(),
                    attempts=outcome.attempts,
                    token_usage=outcome.token_usage or {},
                )
                artifacts[spec.chapter_id] = art
                store.save_chapter(art, manifest)

        # Stage: Audit & Publication (for mode 'audit' or 'both')
        published = False
        if cfg.mode in ("audit", "both"):
            peer_map = {
                cid: art.content for cid, art in artifacts.items() if art.content is not None
            }
            for spec in planned.chapters:
                if spec.chapter_id not in target_set:
                    continue
                if repair_set and spec.chapter_id not in repair_set:
                    continue

                art = artifacts.get(spec.chapter_id)
                if art is None:
                    art = ChapterArtifact(
                        chapter_id=spec.chapter_id,
                        status=ChapterStatus.AUDITED_FAIL.value,
                        input_hash=_input_hash(spec),
                        error="Missing generated chapter artifact for audit.",
                    )
                    artifacts[spec.chapter_id] = art

                # If already skipped as AUDITED_PASS on resume, keep unless peer changed
                if (
                    cfg.resume
                    and not repair_set
                    and cfg.mode == "both"
                    and art.status == ChapterStatus.AUDITED_PASS.value
                ):
                    continue

                # Reconstruct EvidenceBundle for citation verification
                ev_bundle = None
                if art.evidence:
                    ev_dict = art.evidence
                    from sop_pipeline.models import ChunkRecord, RetrievedChunk

                    rec_list = [
                        RetrievedChunk(
                            chunk=ChunkRecord(**r["chunk"]),
                            bm25_score=r["bm25_score"],
                            vector_score=r["vector_score"],
                            rrf_score=r["rrf_score"],
                            authority_boost=r["authority_boost"],
                            final_score=r["final_score"],
                        )
                        for r in ev_dict.get("retrieved", [])
                    ]
                    ev_bundle = EvidenceBundle(
                        chapter_id=spec.chapter_id,
                        queries=ev_dict.get("queries", []),
                        retrieved=rec_list,
                        abstained=bool(ev_dict.get("abstained", False)),
                        abstention_reason=ev_dict.get("abstention_reason", ""),
                        warnings=ev_dict.get("warnings", []),
                    )

                report = auditor.audit_chapter(
                    spec=spec,
                    chapter_json=art.content,
                    static_registry=planned.static_registry,
                    evidence=ev_bundle,
                    peer_chapters=peer_map,
                )
                art.audit = report.to_dict()
                if art.status == ChapterStatus.ABSTAINED.value:
                    pass  # preserve ABSTAINED semantics while attaching audit report
                else:
                    art.status = (
                        ChapterStatus.AUDITED_PASS.value
                        if report.passed
                        else ChapterStatus.AUDITED_FAIL.value
                    )
                store.save_chapter(art, manifest)

            pub_result = PublisherAgent.publish(
                sop_id=planned.sop_id,
                sop_title=planned.sop_title,
                specs=planned.chapters,
                artifacts=artifacts,
                output_dir=run_dir,
                static_version=planned.static_registry.version,
                campus_profile=planned.campus_profile,
            )
            published = pub_result.published

        chapter_statuses = {
            cid: artifacts[cid].status if cid in artifacts else ChapterStatus.PENDING.value
            for cid in chapter_ids
        }

        # Determine final run status & exit code
        if cfg.mode == "generate":
            all_gen_ok = all(
                chapter_statuses[cid] in (ChapterStatus.GENERATED.value, ChapterStatus.AUDITED_PASS.value)
                for cid in target_set
            )
            any_gen_ok = any(
                chapter_statuses[cid] in (ChapterStatus.GENERATED.value, ChapterStatus.AUDITED_PASS.value)
                for cid in target_set
            )
            run_status = (
                RunStatus.COMPLETED
                if all_gen_ok
                else (RunStatus.PARTIAL_BLOCKED if any_gen_ok else RunStatus.FAILED)
            )
            if all_gen_ok:
                exit_code = ExitCode.SUCCESS
            elif abstention_failures > 0:
                exit_code = ExitCode.RAG_ABSTENTION_FAILURE
            elif provider_failures > 0:
                exit_code = ExitCode.PROVIDER_FAILURE
            else:
                exit_code = ExitCode.AUDIT_OR_PUBLICATION_FAILED
        else:
            all_pass = all(s == ChapterStatus.AUDITED_PASS.value for s in chapter_statuses.values())
            any_pass = any(s == ChapterStatus.AUDITED_PASS.value for s in chapter_statuses.values())
            if all_pass and published:
                run_status = RunStatus.COMPLETED
                exit_code = ExitCode.SUCCESS
            elif any_pass:
                run_status = RunStatus.PARTIAL_BLOCKED
                if abstention_failures > 0:
                    exit_code = ExitCode.RAG_ABSTENTION_FAILURE
                elif provider_failures > 0:
                    exit_code = ExitCode.PROVIDER_FAILURE
                else:
                    exit_code = ExitCode.AUDIT_OR_PUBLICATION_FAILED
            else:
                run_status = RunStatus.FAILED
                exit_code = (
                    ExitCode.PROVIDER_FAILURE
                    if provider_failures > 0
                    else ExitCode.AUDIT_OR_PUBLICATION_FAILED
                )

        summary = {
            "mode": cfg.mode,
            "published": published,
            "chapter_statuses": chapter_statuses,
            "ingest_summary": ingest_summary,
            "exit_code": exit_code,
        }
        store.finalize_run(manifest, run_status, summary)

        return SOPRunResult(
            run_id=run_id,
            status=run_status.value,
            exit_code=exit_code,
            published=published,
            chapter_statuses=chapter_statuses,
            output_dir=run_dir,
        )
