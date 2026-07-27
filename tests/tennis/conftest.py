"""Ensure tennis test helpers are importable (mirrors tests/ingestion)."""

from __future__ import annotations

import sys
from pathlib import Path

TENNIS_TESTS = Path(__file__).resolve().parent
if str(TENNIS_TESTS) not in sys.path:
    sys.path.insert(0, str(TENNIS_TESTS))
