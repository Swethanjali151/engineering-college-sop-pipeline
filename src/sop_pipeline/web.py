"""Local web server serving the interactive SOP Dashboard (docs/) and live Python pipeline API."""

from __future__ import annotations

import argparse
import functools
import json
import sys
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from sop_pipeline.config import PipelineConfig
from sop_pipeline.pipeline import SOPPipelineRunner


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = PROJECT_ROOT / "docs"


class SOPWebHandler(SimpleHTTPRequestHandler):
    """Serves static GitHub Pages files from docs/ plus live /api/ endpoints when run locally."""

    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, directory=directory or str(DOCS_DIR), **kwargs)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True, "mode": "local_live", "docs_dir": str(DOCS_DIR)})
            return
        super().do_GET()

    def do_POST(self) -> None:
        if self.path != "/api/run":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown API endpoint: {self.path}"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            req = json.loads(body)
        except json.JSONDecodeError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON request: {exc}"})
            return

        mode = str(req.get("mode", "both"))
        run_id = str(req.get("run_id", "web-live-run"))
        fault_profile = str(req.get("fault_profile", "none"))
        resume = bool(req.get("resume", False))
        repair = req.get("repair_chapters") or None
        chapters = req.get("target_chapters") or None

        cfg = PipelineConfig.resolve(
            cli_overrides={
                "mode": mode,
                "run_id": run_id,
                "fault_profile": fault_profile,
                "resume": resume,
                "repair_chapters": repair,
                "target_chapters": chapters,
                "output_dir": PROJECT_ROOT / "runs",
                "corpus_dir": PROJECT_ROOT / "corpora",
                "static_registry_path": PROJECT_ROOT / "config" / "static_registry.json",
                "chapter_plan_path": PROJECT_ROOT / "config" / "chapter_plan.json",
                "campus_profile_path": PROJECT_ROOT / "config" / "campus_profile.json",
            },
            dotenv_path=PROJECT_ROOT / ".env",
        )
        result = SOPPipelineRunner(cfg).run()

        chapter_details: dict[str, Any] = {}
        chapters_dir = result.output_dir / "chapters"
        if chapters_dir.exists():
            for ch_file in sorted(chapters_dir.glob("*.json")):
                chapter_details[ch_file.stem] = json.loads(ch_file.read_text(encoding="utf-8"))

        pub_report = {}
        pub_path = result.output_dir / "publication_report.json"
        if pub_path.exists():
            pub_report = json.loads(pub_path.read_text(encoding="utf-8"))

        sop_md = ""
        md_path = result.output_dir / "SOP_COMPLETE.md"
        if md_path.exists():
            sop_md = md_path.read_text(encoding="utf-8")

        self._send_json(
            HTTPStatus.OK,
            {
                "result": result.to_dict(),
                "chapters": chapter_details,
                "publication_report": pub_report,
                "sop_markdown": sop_md,
            },
        )


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    handler = functools.partial(SOPWebHandler, directory=str(DOCS_DIR))
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve local SOP Pipeline web dashboard and API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    server = create_server(host=args.host, port=args.port)
    print(f"SOP Dashboard & Live API running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down local server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
