"""LiveTennisAPI smoke (replaces API-Tennis T0-4 smoke).

Hits ``GET /matches?status=live`` when ``LIVETENNIS_API_KEY`` is set.
Exits 0 on success; skips cleanly (exit 0) when the key is absent.
Never logs the API key. No bulk ingestion.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from settings import Settings, load_settings
from tennis.ingestion.providers.livetennis import LIVETENNIS_BASE

DEFAULT_NOTES_PATH = Path("docs/tennis/m1_livetennisapi_notes.md")


def _key_present(settings: Settings) -> bool:
    secret = settings.livetennis_api_key
    if secret is None:
        return False
    return bool(secret.get_secret_value().strip())


def run_smoke(
    settings: Settings,
    *,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Call GET /matches?status=live; return a redacted summary (never includes the key)."""
    if not _key_present(settings):
        raise RuntimeError("livetennis_api_key not set (env: LIVETENNIS_API_KEY)")

    api_key = settings.livetennis_api_key
    assert api_key is not None
    headers = {
        "Authorization": f"Bearer {api_key.get_secret_value()}",
        "Accept": "application/json",
    }
    url = f"{LIVETENNIS_BASE}/matches"
    with httpx.Client(timeout=timeout_seconds) as client:
        response = client.get(url, params={"status": "live", "limit": 5}, headers=headers)

    if response.status_code == 401:
        raise RuntimeError("LiveTennisAPI unauthorized — check LIVETENNIS_API_KEY")
    if response.status_code == 403:
        raise RuntimeError("LiveTennisAPI upgrade_required on /matches?status=live")
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError("unexpected LiveTennisAPI payload shape")

    data = payload.get("data")
    match_count = len(data) if isinstance(data, list) else None
    sample_keys: list[str] = []
    if isinstance(data, list) and data and isinstance(data[0], dict):
        sample_keys = sorted(str(k) for k in data[0].keys())

    return {
        "endpoint": "GET /matches?status=live",
        "base_url": LIVETENNIS_BASE,
        "http_status": response.status_code,
        "match_count": match_count,
        "sample_result_keys": sample_keys,
        "auth_ok": True,
        "note": "Key never logged; response body not persisted in full.",
    }


def write_coverage_notes(path: Path, summary: dict[str, Any] | None, skipped: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if skipped:
        body = """# LiveTennisAPI smoke notes

**Status:** skipped — `LIVETENNIS_API_KEY` not set in environment.

## How to run

```bash
# With key in .env (never commit .env):
uv run python -m tennis.ingestion.smoke_livetennis
```

## Coverage questions for the live trial (Basic plan)

- ATP / WTA / Challenger singles depth on completed history
- Historical window (docs: 2026 season onward from late April 2026)
- Rate limits (Basic: 60 req/min · 10k/day)
- Retirement / walkover flags via `event_status` if present
- Rankings: no dedicated standings endpoint — player `ranking` fields only

No bulk ingestion until this smoke exits 0 with a real key.
"""
    else:
        assert summary is not None
        body = f"""# LiveTennisAPI smoke notes

**Status:** live smoke succeeded (key present; value not recorded).

## Result summary (redacted)

```json
{json.dumps(summary, indent=2, sort_keys=True)}
```

## Coverage notes (fill after inspecting dashboard / responses)

- ATP / WTA / Challenger depth: _(fill)_
- Historical fixtures / set-score availability: _(fill from GET /history/matches)_
- Rate limits and daily quota: Basic = 60/min · 10k/day (docs)
- Retirement / walkover flags: _(fill from event_status)_

**Gate:** no bulk ingestion until owner is satisfied with coverage.
"""
    path.write_text(body, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LiveTennisAPI smoke")
    parser.add_argument(
        "--notes",
        type=Path,
        default=DEFAULT_NOTES_PATH,
        help="Path for coverage notes markdown",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    if not _key_present(settings):
        print("SKIP: LIVETENNIS_API_KEY not set — no live LiveTennisAPI call.")
        write_coverage_notes(args.notes, summary=None, skipped=True)
        print(f"Wrote skip notes to {args.notes}")
        return 0

    try:
        summary = run_smoke(settings)
    except RuntimeError as exc:
        print(json.dumps({"success": False, "error": str(exc)}, indent=2))
        print(
            "Smoke failed — leaving existing coverage notes unchanged. "
            f"(Expected notes path: {args.notes})"
        )
        return 1

    print(json.dumps(summary, indent=2, sort_keys=True))
    write_coverage_notes(args.notes, summary=summary, skipped=False)
    print(f"Wrote coverage notes to {args.notes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
