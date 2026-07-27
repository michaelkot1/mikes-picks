"""Deprecated shim — use ``tennis.ingestion.smoke_livetennis``.

Kept so older docs/commands fail with a clear redirect instead of hitting
api-tennis.com.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    print(
        "DEPRECATED: API-Tennis smoke removed. "
        "Use: uv run python -m tennis.ingestion.smoke_livetennis "
        "(env: LIVETENNIS_API_KEY).",
        file=sys.stderr,
    )
    from tennis.ingestion.smoke_livetennis import main as livetennis_main

    return livetennis_main(argv)


if __name__ == "__main__":
    sys.exit(main())
