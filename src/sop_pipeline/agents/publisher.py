"""PublisherAgent: enforces publication gate and compiles final Markdown + JSON SOP."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sop_pipeline.checkpoint import atomic_write_json
from sop_pipeline.models import ChapterArtifact, ChapterSpec, ChapterStatus


@dataclass
class PublicationResult:
    published: bool
    reason: str
    markdown_path: Path | None = None
    json_path: Path | None = None
    blocking_chapters: list[str] | None = None


class PublisherAgent:
    """Blocks incomplete/failing SOPs and compiles complete audited SOP deliverables."""

    @staticmethod
    def publish(
        sop_id: str,
        sop_title: str,
        specs: list[ChapterSpec],
        artifacts: dict[str, ChapterArtifact],
        output_dir: Path,
        static_version: str,
        campus_profile: dict[str, Any],
    ) -> PublicationResult:
        blocking: list[str] = []
        for spec in specs:
            art = artifacts.get(spec.chapter_id)
            if art is None or art.status != ChapterStatus.AUDITED_PASS.value or not art.content:
                blocking.append(spec.chapter_id)

        if blocking:
            report = {
                "sop_id": sop_id,
                "published": False,
                "reason": f"Publication gate blocked SOP: chapters not in AUDITED_PASS state: {blocking}",
                "blocking_chapters": blocking,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
            atomic_write_json(output_dir / "publication_report.json", report)
            return PublicationResult(
                published=False,
                reason=report["reason"],
                blocking_chapters=blocking,
            )

        ordered_contents = [artifacts[s.chapter_id].content for s in specs if artifacts[s.chapter_id].content]
        all_citations = sorted(
            {c for ch in ordered_contents for c in ch.get("citations", [])}
        )

        bundle = {
            "sop_id": sop_id,
            "sop_title": sop_title,
            "static_version": static_version,
            "campus_profile": campus_profile,
            "published_at": datetime.now(timezone.utc).isoformat(),
            "chapters": ordered_contents,
            "citations_index": all_citations,
        }
        json_path = output_dir / "SOP_COMPLETE.json"
        atomic_write_json(json_path, bundle)

        md_lines = [
            f"# {sop_title}",
            "",
            f"- **SOP ID**: `{sop_id}`",
            f"- **Institution**: {campus_profile.get('institution_name', 'Engineering College')}",
            f"- **Static Registry Version**: `{static_version}`",
            f"- **Emergency Helplines**: National Emergency `112` | Tele-MANAS `14416` / `1800-891-4416` | KIRAN `1800-599-0019`",
            "",
        ]
        for ch in ordered_contents:
            md_lines.append(f"## {ch['chapter_id']}: {ch['title']}")
            md_lines.append(f"**Objective:** {ch['objective']}")
            md_lines.append("")
            md_lines.append(ch["summary"])
            md_lines.append("")
            md_lines.append("### Procedures")
            for proc in ch.get("procedures", []):
                md_lines.append(
                    f"{proc.get('step', '-')}. **{proc.get('actor', '')}**: {proc.get('action', '')} "
                    f"*(SLA: {proc.get('sla', 'N/A')})* `{proc.get('citation', '')}`"
                )
            md_lines.append("")
            md_lines.append("### Roles & SLAs")
            for role in ch.get("roles_and_slas", []):
                md_lines.append(f"- **{role.get('role', '')}**: {role.get('responsibility', '')} (SLA: {role.get('sla', '')})")
            md_lines.append("")
            md_lines.append(f"**Citations:** {', '.join(ch.get('citations', []))}")
            md_lines.append("")

        md_path = output_dir / "SOP_COMPLETE.md"
        md_path.write_text("\n".join(md_lines), encoding="utf-8")

        atomic_write_json(
            output_dir / "publication_report.json",
            {
                "sop_id": sop_id,
                "published": True,
                "json_path": str(json_path),
                "markdown_path": str(md_path),
                "published_at": bundle["published_at"],
            },
        )
        return PublicationResult(
            published=True,
            reason="All chapters audited and publication gate passed.",
            markdown_path=md_path,
            json_path=json_path,
        )
