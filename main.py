"""Sandbox entrypoint (program/v1, Python 3.13, stdlib only).

Copies PREDICTED.json from the repository root (/bot) into /output so the
house can read the bind-by-receipt file and score the signed predicted.gg
window. Runs offline with no secrets; the live bot is python/main.py and
runs on the entrant's own machine. Only writes inside the output directory,
never removes it, so the copy is byte-identical on both grader runs.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        data = src.read_bytes()
    except OSError as exc:
        print(f"PREDICTED.json could not be read from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    if not data.strip():
        print("PREDICTED.json is empty", file=sys.stderr)
        return 1
    dst.write_bytes(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
