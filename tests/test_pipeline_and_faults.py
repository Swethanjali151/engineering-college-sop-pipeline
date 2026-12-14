"""Comprehensive end-to-end and fault-injection tests covering all Section 2.1 requirements."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from sop_pipeline.config import PipelineConfig
from sop_pipeline.models import ChapterStatus, ExitCode, RunStatus
from sop_pipeline.pipeline import SOPPipelineRunner


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestPipelineAndFaultInjections(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="sop_pipe_test_"))
        self.output_dir = self.tmp_dir / "runs"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _base_config(self, **overrides) -> PipelineConfig:
        cfg = PipelineConfig(
            mode="both",
            run_id="test-run",
            output_dir=self.output_dir,
            corpus_dir=PROJECT_ROOT / "corpora",
            static_registry_path=PROJECT_ROOT / "config" / "static_registry.json",
            chapter_plan_path=PROJECT_ROOT / "config" / "chapter_plan.json",
            campus_profile_path=PROJECT_ROOT / "config" / "campus_profile.json",
            max_retries=1,
        )
        for k, v in overrides.items():
            setattr(cfg, k, v)
        return cfg

    def test_happy_path_full_pipeline_publishes_sop(self) -> None:
        res = SOPPipelineRunner(self._base_config(run_id="happy")).run()
        self.assertEqual(res.exit_code, ExitCode.SUCCESS)
        self.assertEqual(res.status, RunStatus.COMPLETED.value)
        self.assertTrue(res.published)
        self.assertTrue((res.output_dir / "SOP_COMPLETE.md").exists())
        self.assertTrue((res.output_dir / "SOP_COMPLETE.json").exists())
        self.assertTrue(all(s == ChapterStatus.AUDITED_PASS.value for s in res.chapter_statuses.values()))

    def test_fault_01_malformed_truncated_json_and_transient_recovery(self) -> None:
        # Permanent malformed JSON on CH02 -> CH02 fails, other chapters continue, publication blocked
        res = SOPPipelineRunner(self._base_config(run_id="malformed", fault_profile="malformed_json")).run()
        self.assertEqual(res.exit_code, ExitCode.AUDIT_OR_PUBLICATION_FAILED)
        self.assertFalse(res.published)
        self.assertEqual(res.chapter_statuses["CH02"], ChapterStatus.AUDITED_FAIL.value)
        self.assertEqual(res.chapter_statuses["CH01"], ChapterStatus.AUDITED_PASS.value)
        self.assertEqual(res.chapter_statuses["CH08"], ChapterStatus.AUDITED_PASS.value)

        # Transient malformed JSON on attempt 1 recovers on retry attempt 2
        res_ok = SOPPipelineRunner(
            self._base_config(run_id="transient-malformed", fault_profile="transient_malformed_then_ok")
        ).run()
        self.assertEqual(res_ok.exit_code, ExitCode.SUCCESS)
        self.assertTrue(res_ok.published)

    def test_fault_02_repeated_unresolved_placeholder_and_targeted_repair(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="placeholder-run", fault_profile="unresolved_placeholder")
        ).run()
        self.assertFalse(res.published)
        self.assertEqual(res.chapter_statuses["CH03"], ChapterStatus.AUDITED_FAIL.value)
        ch03 = json.loads((res.output_dir / "chapters" / "CH03.json").read_text(encoding="utf-8"))
        self.assertIn("HF_UNRESOLVED_PLACEHOLDER", ch03["audit"]["hard_fails"])
        self.assertFalse((res.output_dir / "SOP_COMPLETE.md").exists())

        # Targeted repair fixes only CH03 and unlocks publication
        repaired = SOPPipelineRunner(
            self._base_config(
                run_id="placeholder-run",
                resume=True,
                repair_chapters=["CH03"],
                fault_profile="unresolved_placeholder",
            )
        ).run()
        self.assertEqual(repaired.exit_code, ExitCode.SUCCESS)
        self.assertTrue(repaired.published)
        self.assertTrue((repaired.output_dir / "SOP_COMPLETE.md").exists())

    def test_fault_03_unsupported_claim_missing_evidence_and_unrelated_work_continues(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="unsupported", fault_profile="unsupported_claim")
        ).run()
        self.assertFalse(res.published)
        self.assertEqual(res.status, RunStatus.PARTIAL_BLOCKED.value)
        self.assertEqual(res.chapter_statuses["CH02"], ChapterStatus.AUDITED_FAIL.value)
        # Audit failure on CH02 did NOT stop unrelated chapters
        for cid in ("CH01", "CH03", "CH04", "CH05", "CH06", "CH07", "CH08"):
            self.assertEqual(res.chapter_statuses[cid], ChapterStatus.AUDITED_PASS.value)

        ch02 = json.loads((res.output_dir / "chapters" / "CH02.json").read_text(encoding="utf-8"))
        self.assertIn("HF_UNSUPPORTED_CLAIM", ch02["audit"]["hard_fails"])

    def test_fault_04_rag_no_adequate_evidence_abstention(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="rag-abstain", fault_profile="rag_no_evidence")
        ).run()
        self.assertEqual(res.exit_code, ExitCode.RAG_ABSTENTION_FAILURE)
        self.assertFalse(res.published)
        self.assertEqual(res.chapter_statuses["CH04"], ChapterStatus.ABSTAINED.value)
        self.assertEqual(res.chapter_statuses["CH01"], ChapterStatus.AUDITED_PASS.value)

    def test_fault_05_static_conflict_and_stale_static_version(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="static-conflict", fault_profile="static_conflict")
        ).run()
        self.assertFalse(res.published)
        ch03 = json.loads((res.output_dir / "chapters" / "CH03.json").read_text(encoding="utf-8"))
        self.assertIn("HF_STATIC_CONFLICT", ch03["audit"]["hard_fails"])

        # Expected static version mismatch fails cleanly with INTEGRITY_OR_STALE_CHECKPOINT
        stale_ver = SOPPipelineRunner(
            self._base_config(run_id="stale-static-ver", expected_static_version="2024.0.0")
        ).run()
        self.assertEqual(stale_ver.exit_code, ExitCode.INTEGRITY_OR_STALE_CHECKPOINT)
        self.assertFalse(stale_ver.published)

    def test_fault_06_injection_leak_caught_by_auditor(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="inj-leak", fault_profile="injection_leak")
        ).run()
        self.assertFalse(res.published)
        ch04 = json.loads((res.output_dir / "chapters" / "CH04.json").read_text(encoding="utf-8"))
        self.assertIn("HF_INJECTION_CONTAMINATION", ch04["audit"]["hard_fails"])

    def test_fault_07_provider_timeout_retry_exhaustion_and_chapter_continuation(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="timeout-run", fault_profile="provider_timeout", max_retries=2)
        ).run()
        self.assertEqual(res.exit_code, ExitCode.PROVIDER_FAILURE)
        self.assertFalse(res.published)
        self.assertEqual(res.status, RunStatus.PARTIAL_BLOCKED.value)
        # CH03 failed permanently after retries, all other 7 chapters continued and passed!
        self.assertEqual(res.chapter_statuses["CH03"], ChapterStatus.AUDITED_FAIL.value)
        for cid in ("CH01", "CH02", "CH04", "CH05", "CH06", "CH07", "CH08"):
            self.assertEqual(res.chapter_statuses[cid], ChapterStatus.AUDITED_PASS.value)

    def test_fault_08_cross_chapter_contradiction_and_publication_gate(self) -> None:
        res = SOPPipelineRunner(
            self._base_config(run_id="cross-contra", fault_profile="cross_chapter_contradiction")
        ).run()
        self.assertFalse(res.published)
        ch06 = json.loads((res.output_dir / "chapters" / "CH06.json").read_text(encoding="utf-8"))
        self.assertIn("HF_CROSS_CHAPTER_CONTRADICTION", ch06["audit"]["hard_fails"])
        pub_report = json.loads((res.output_dir / "publication_report.json").read_text(encoding="utf-8"))
        self.assertFalse(pub_report["published"])
        self.assertIn("CH06", pub_report["blocking_chapters"])

    def test_fault_09_sop_batch_continuation(self) -> None:
        prof1 = self.tmp_dir / "campus_a.json"
        prof2 = self.tmp_dir / "campus_b.json"
        base_prof = json.loads((PROJECT_ROOT / "config" / "campus_profile.json").read_text(encoding="utf-8"))
        prof1.write_text(json.dumps({**base_prof, "institution_name": "Campus Alpha"}), encoding="utf-8")
        prof2.write_text(json.dumps({**base_prof, "institution_name": "Campus Beta"}), encoding="utf-8")

        res = SOPPipelineRunner(
            self._base_config(
                run_id="batch-run",
                batch_profiles=[prof1, prof2],
                fault_profile="static_conflict:sop1",
            )
        ).run()
        self.assertEqual(res.status, RunStatus.PARTIAL_BLOCKED.value)
        self.assertFalse(res.published)
        batch_summary = json.loads((res.output_dir / "batch_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(batch_summary["sops"][0]["status"], RunStatus.PARTIAL_BLOCKED.value)
        self.assertEqual(batch_summary["sops"][1]["status"], RunStatus.COMPLETED.value)
        self.assertTrue(batch_summary["sops"][1]["published"])


if __name__ == "__main__":
    unittest.main()
