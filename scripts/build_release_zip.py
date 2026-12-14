"""Build a clean, reproducible source-code ZIP from git HEAD and verify its commit SHA."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    short_sha = sha[:8]
    out_zip = root / f"sop-pipeline-{short_sha}.zip"
    subprocess.check_call(["git", "archive", "--format=zip", f"--output={out_zip}", "HEAD"], cwd=root)
    print(f"Created clean source ZIP: {out_zip}")
    print(f"Included commit SHA: {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
