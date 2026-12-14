"""Tests for CLI modes, config precedence, resume after interruption, and stale checkpoint detection."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from sop_pipeline.cli import main as cli_main
from sop_pipeline.config import PipelineConfig
from sop_pipeline.models import ChapterStatus, ExitCode


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestCLIAndResume(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="sop_cli_test_"))
        self.output_dir = self.tmp_dir / "runs"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_config_precedence_cli_over_env_over_dotenv(self) -> None:
        env_file = self.tmp_dir / ".env"
        env_file.write_text("SOP_RAG_TOP_K=4\nSOP_MAX_RETRIES=5\n", encoding="utf-8")
        old_val = os.environ.get("SOP_RAG_TOP_K")
        try:
            os.environ["SOP_RAG_TOP_K"] = "7"
            cfg = PipelineConfig.resolve(
                cli_overrides={"rag_top_k": 9},
                dotenv_path=env_file,
            )
            self.assertEqual(cfg.rag_top_k, 9)      # CLI wins over OS env
            self.assertEqual(cfg.max_retries, 5)    # .env used when OS env & CLI absent
        finally:
            if old_val is None:
                os.environ.pop("SOP_RAG_TOP_K", None)
            else:
                os.environ["SOP_RAG_TOP_K"] = old_val

    def test_generate_only_then_audit_only_via_cli(self) -> None:
        code_gen = cli_main([
            "--mode", "generate",
            "--run-id", "cli-split",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(PROJECT_ROOT / "config" / "static_registry.json"),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_gen, ExitCode.SUCCESS)
        self.assertFalse((self.output_dir / "cli-split" / "SOP_COMPLETE.md").exists())

        code_audit = cli_main([
            "--mode", "audit",
            "--run-id", "cli-split",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(PROJECT_ROOT / "config" / "static_registry.json"),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_audit, ExitCode.SUCCESS)
        self.assertTrue((self.output_dir / "cli-split" / "SOP_COMPLETE.md").exists())

    def test_resume_after_interrupted_run_and_stale_checkpoint_detection(self) -> None:
        # Simulate interrupted run where only CH01..CH03 completed
        code_part = cli_main([
            "--mode", "both",
            "--run-id", "interrupted-run",
            "--chapters", "CH01,CH02,CH03",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(PROJECT_ROOT / "config" / "static_registry.json"),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_part, ExitCode.AUDIT_OR_PUBLICATION_FAILED)  # CH04..CH08 missing -> publication blocked
        ch01_before = json.loads((self.output_dir / "interrupted-run" / "chapters" / "CH01.json").read_text(encoding="utf-8"))
        self.assertEqual(ch01_before["status"], ChapterStatus.AUDITED_PASS.value)

        # Resume without --chapters completes remaining CH04..CH08 while preserving CH01..CH03 timestamp
        code_resumed = cli_main([
            "--mode", "both",
            "--run-id", "interrupted-run",
            "--resume",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(PROJECT_ROOT / "config" / "static_registry.json"),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_resumed, ExitCode.SUCCESS)
        ch01_after = json.loads((self.output_dir / "interrupted-run" / "chapters" / "CH01.json").read_text(encoding="utf-8"))
        self.assertEqual(ch01_before["updated_at"], ch01_after["updated_at"])
        self.assertTrue((self.output_dir / "interrupted-run" / "SOP_COMPLETE.md").exists())

        # Modify static_registry copy -> stale checkpoint error (exit code 5)
        static_copy = self.tmp_dir / "static_modified.json"
        static_data = json.loads((PROJECT_ROOT / "config" / "static_registry.json").read_text(encoding="utf-8"))
        static_data["static_version"] = "2026.2.0"
        static_copy.write_text(json.dumps(static_data), encoding="utf-8")

        code_stale = cli_main([
            "--mode", "both",
            "--run-id", "interrupted-run",
            "--resume",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(static_copy),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_stale, ExitCode.INTEGRITY_OR_STALE_CHECKPOINT)

    def test_context_budgeter_cushion_and_truncation_detection(self) -> None:
        from sop_pipeline.context_budget import ContextBudgeter

        budgeter = ContextBudgeter(max_context_tokens=1000, cushion_ratio=0.15, default_max_output=500)
        assembled, budget, trimmed = budgeter.fit_prompt_with_evidence(
            header_prompt="x" * 1200,
            evidence_blocks=["e1 " * 200, "e2 " * 200, "e3 " * 200],
            desired_output_tokens=500,
        )
        self.assertGreaterEqual(trimmed, 1)
        self.assertLessEqual(budget.capped_output_tokens, 500)

        trunc, reason = budgeter.detect_truncation('{"chapter_id": "CH01"', finish_reason="length")
        self.assertTrue(trunc)
        self.assertIn("length", reason)

        ok_trunc, _ = budgeter.detect_truncation('{"chapter_id": "CH01"}', finish_reason="stop")
        self.assertFalse(ok_trunc)

    def test_audit_mode_isolates_failure_without_stopping_other_chapters(self) -> None:
        # First generate cleanly
        code_gen = cli_main([
            "--mode", "generate",
            "--run-id", "audit-isolate",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(PROJECT_ROOT / "config" / "static_registry.json"),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_gen, ExitCode.SUCCESS)

        # Tamper CH03 artifact on disk to introduce an unresolved placeholder
        ch03_path = self.output_dir / "audit-isolate" / "chapters" / "CH03.json"
        ch03_art = json.loads(ch03_path.read_text(encoding="utf-8"))
        ch03_art["content"]["summary"] += " [TBD_VERIFY_ROOM]"
        ch03_path.write_text(json.dumps(ch03_art, indent=2), encoding="utf-8")

        code_audit = cli_main([
            "--mode", "audit",
            "--run-id", "audit-isolate",
            "--output-dir", str(self.output_dir),
            "--corpus-dir", str(PROJECT_ROOT / "corpora"),
            "--static-registry", str(PROJECT_ROOT / "config" / "static_registry.json"),
            "--chapter-plan", str(PROJECT_ROOT / "config" / "chapter_plan.json"),
            "--campus-profile", str(PROJECT_ROOT / "config" / "campus_profile.json"),
        ])
        self.assertEqual(code_audit, ExitCode.AUDIT_OR_PUBLICATION_FAILED)
        manifest = json.loads((self.output_dir / "audit-isolate" / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["chapters"]["CH03"], ChapterStatus.AUDITED_FAIL.value)
        for cid in ("CH01", "CH02", "CH04", "CH05", "CH06", "CH07", "CH08"):
            self.assertEqual(manifest["chapters"][cid], ChapterStatus.AUDITED_PASS.value)
        self.assertFalse((self.output_dir / "audit-isolate" / "SOP_COMPLETE.md").exists())

    def test_web_dashboard_server_and_github_pages_assets(self) -> None:
        import io
        from unittest.mock import MagicMock
        from sop_pipeline.web import SOPWebHandler

        self.assertTrue((PROJECT_ROOT / "docs" / "index.html").exists())
        self.assertTrue((PROJECT_ROOT / "docs" / "styles.css").exists())
        self.assertTrue((PROJECT_ROOT / "docs" / "app.js").exists())
        showcase = json.loads((PROJECT_ROOT / "docs" / "data" / "sop_showcase.json").read_text(encoding="utf-8"))
        self.assertIn("none", showcase["scenarios"])
        self.assertTrue(showcase["scenarios"]["none"]["result"]["published"])

        # Exercise SOPWebHandler /api/health and /api/run without binding a socket
        out_buf = io.BytesIO()
        handler = SOPWebHandler.__new__(SOPWebHandler)
        handler.path = "/api/health"
        handler.wfile = out_buf
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        handler.do_GET()
        health = json.loads(out_buf.getvalue().decode("utf-8"))
        self.assertTrue(health["ok"])
        self.assertEqual(health["mode"], "local_live")

        req_body = json.dumps({"mode": "both", "run_id": "web-unit-test", "fault_profile": "none"}).encode("utf-8")
        post_out = io.BytesIO()
        post_handler = SOPWebHandler.__new__(SOPWebHandler)
        post_handler.path = "/api/run"
        post_handler.headers = {"Content-Length": str(len(req_body))}
        post_handler.rfile = io.BytesIO(req_body)
        post_handler.wfile = post_out
        post_handler.send_response = MagicMock()
        post_handler.send_header = MagicMock()
        post_handler.end_headers = MagicMock()
        try:
            post_handler.do_POST()
            post_payload = json.loads(post_out.getvalue().decode("utf-8"))
            self.assertTrue(post_payload["result"]["published"])
            self.assertEqual(post_payload["result"]["exit_code"], ExitCode.SUCCESS)
        finally:
            shutil.rmtree(PROJECT_ROOT / "runs" / "web-unit-test", ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
