"""Launch Streamlit live odds board on port 8010.

Usage:
    uv run python -m tennis.display
    uv run streamlit run src/tennis/display/app.py --server.port 8010
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DEFAULT_PORT = 8010


def main(argv: list[str] | None = None) -> int:
    del argv
    app = Path(__file__).resolve().parent / "app.py"
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.port",
        str(DEFAULT_PORT),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
    ]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
