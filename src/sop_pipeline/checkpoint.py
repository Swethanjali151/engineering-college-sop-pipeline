"""Atomic checkpoint / resume state machine with SHA-256 hash verification and stale detection."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sop_pipeline.models import ChapterArtifact, ChapterStatus, RunStatus
from sop_pipeline.static_registry import canonical_sha256


class StaleCheckpointError(RuntimeError):
    """Raised when checkpoint hashes do not match current static/campus/corpus inputs."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)


class CheckpointStore:
    """Manages per-run checkpoint manifest and per-chapter persisted artifacts."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.chapters_dir = run_dir / "chapters"
        self.checkpoint_path = run_dir / "checkpoint.json"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.chapters_dir.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        return self.checkpoint_path.exists()

    def load_manifest(self) -> dict[str, Any]:
        return json.loads(self.checkpoint_path.read_text(encoding="utf-8"))

    def initialize_or_validate(
        self,
        run_id: str,
        global_hashes: dict[str, str],
        chapter_ids: list[str],
        resume: bool,
        allow_stale_resume: bool = False,
    ) -> dict[str, Any]:
        if resume and self.exists():
            manifest = self.load_manifest()
            stored_hashes = manifest.get("global_hashes", {})
            mismatches = [
                k for k, v in global_hashes.items() if stored_hashes.get(k) != v
            ]
            if mismatches and not allow_stale_resume:
                raise StaleCheckpointError(
                    f"Stale checkpoint detected for run '{run_id}'. Changed inputs: {mismatches}. "
                    "Start a new run-id or pass --allow-stale-resume to invalidate & rebuild affected chapters."
                )
            if mismatches and allow_stale_resume:
                manifest["global_hashes"] = global_hashes
                manifest["stale_invalidated_keys"] = mismatches
                for ch_id in chapter_ids:
                    manifest["chapters"][ch_id] = ChapterStatus.PENDING.value
                manifest["updated_at"] = utc_now_iso()
                atomic_write_json(self.checkpoint_path, manifest)
            return manifest

        manifest = {
            "run_id": run_id,
            "status": RunStatus.RUNNING.value,
            "global_hashes": global_hashes,
            "chapters": {ch_id: ChapterStatus.PENDING.value for ch_id in chapter_ids},
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }
        atomic_write_json(self.checkpoint_path, manifest)
        return manifest

    def save_chapter(self, artifact: ChapterArtifact, manifest: dict[str, Any]) -> None:
        artifact.updated_at = utc_now_iso()
        atomic_write_json(self.chapters_dir / f"{artifact.chapter_id}.json", artifact.to_dict())
        manifest["chapters"][artifact.chapter_id] = artifact.status
        manifest["updated_at"] = utc_now_iso()
        atomic_write_json(self.checkpoint_path, manifest)

    def load_chapter(self, chapter_id: str) -> ChapterArtifact | None:
        path = self.chapters_dir / f"{chapter_id}.json"
        if not path.exists():
            return None
        return ChapterArtifact.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def finalize_run(self, manifest: dict[str, Any], status: RunStatus, summary: dict[str, Any]) -> None:
        manifest["status"] = status.value
        manifest["summary"] = summary
        manifest["updated_at"] = utc_now_iso()
        atomic_write_json(self.checkpoint_path, manifest)

    @staticmethod
    def compute_chapter_input_hash(
        chapter_spec_dict: dict[str, Any],
        global_hashes: dict[str, str],
        upstream_hashes: dict[str, str],
    ) -> str:
        return canonical_sha256(
            {
                "chapter_spec": chapter_spec_dict,
                "global_hashes": global_hashes,
                "upstream_hashes": upstream_hashes,
            }
        )
