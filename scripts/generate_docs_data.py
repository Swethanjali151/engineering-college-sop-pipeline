"""Generate pre-computed static JSON showcase data in docs/data/ for GitHub Pages."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from sop_pipeline.config import PipelineConfig
from sop_pipeline.pipeline import SOPPipelineRunner

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def run_snapshot(output_root: Path, run_id: str, fault_profile: str) -> dict:
    cfg = PipelineConfig(
        mode="both",
        run_id=run_id,
        fault_profile=fault_profile,
        output_dir=output_root,
        corpus_dir=PROJECT_ROOT / "corpora",
        static_registry_path=PROJECT_ROOT / "config" / "static_registry.json",
        chapter_plan_path=PROJECT_ROOT / "config" / "chapter_plan.json",
        campus_profile_path=PROJECT_ROOT / "config" / "campus_profile.json",
        max_retries=1,
    )
    res = SOPPipelineRunner(cfg).run()
    chapters = {}
    for ch_file in sorted((res.output_dir / "chapters").glob("*.json")):
        chapters[ch_file.stem] = json.loads(ch_file.read_text(encoding="utf-8"))
    pub_report = json.loads((res.output_dir / "publication_report.json").read_text(encoding="utf-8"))
    md_path = res.output_dir / "SOP_COMPLETE.md"
    sop_md = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    return {
        "result": res.to_dict(),
        "chapters": chapters,
        "publication_report": pub_report,
        "sop_markdown": sop_md,
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="sop_docs_gen_"))
    try:
        scenarios = {
            "none": run_snapshot(tmp, "showcase-clean", "none"),
            "malformed_json": run_snapshot(tmp, "showcase-malformed", "malformed_json"),
            "unresolved_placeholder": run_snapshot(tmp, "showcase-placeholder", "unresolved_placeholder"),
            "unsupported_claim": run_snapshot(tmp, "showcase-unsupported", "unsupported_claim"),
            "rag_no_evidence": run_snapshot(tmp, "showcase-abstain", "rag_no_evidence"),
            "static_conflict": run_snapshot(tmp, "showcase-static", "static_conflict"),
            "provider_timeout": run_snapshot(tmp, "showcase-timeout", "provider_timeout"),
            "cross_chapter_contradiction": run_snapshot(tmp, "showcase-cross", "cross_chapter_contradiction"),
            "injection_leak": run_snapshot(tmp, "showcase-injection", "injection_leak"),
        }
        static_reg = json.loads((PROJECT_ROOT / "config" / "static_registry.json").read_text(encoding="utf-8"))
        campus = json.loads((PROJECT_ROOT / "config" / "campus_profile.json").read_text(encoding="utf-8"))
        payload = {
            "static_registry": static_reg,
            "campus_profile": campus,
            "scenarios": scenarios,
        }
        out_path = PROJECT_ROOT / "docs" / "data" / "sop_showcase.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote static GitHub Pages dataset: {out_path} ({out_path.stat().st_size} bytes)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
