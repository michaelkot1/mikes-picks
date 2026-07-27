"""API-Tennis trial smoke (T0-4).

Hits a cheap endpoint (`get_events`) when ``tennis_api_key`` is set.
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

API_TENNIS_BASE = "https://api.api-tennis.com/tennis/"
DEFAULT_NOTES_PATH = Path("docs/tennis/t0_api_tennis_smoke_notes.md")


def _key_present(settings: Settings) -> bool:
    secret = settings.tennis_api_key
    if secret is None:
        return False
    return bool(secret.get_secret_value().strip())


def run_smoke(
    settings: Settings,
    *,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Call get_events; return a redacted summary (never includes the key)."""
    if not _key_present(settings):
        raise RuntimeError("tennis_api_key not set")

    api_key = settings.tennis_api_key
    assert api_key is not None
    params = {
        "method": "get_events",
        "APIkey": api_key.get_secret_value(),
    }
    with httpx.Client(timeout=timeout_seconds) as client:
        response = client.get(API_TENNIS_BASE, params=params)
        response.raise_for_status()
        payload = response.json()

    if not isinstance(payload, dict):
        raise RuntimeError("unexpected API-Tennis payload shape")

    result = payload.get("result")
    event_count = len(result) if isinstance(result, list) else None
    sample_keys: list[str] = []
    auth_error = False
    error_msg: str | None = None
    if isinstance(result, list) and result:
        first = result[0]
        if isinstance(first, dict):
            sample_keys = sorted(str(k) for k in first.keys())
            if first.get("cod") is not None or str(payload.get("error") or "") in {
                "1",
                "true",
                "True",
            }:
                auth_error = True
                error_msg = str(first.get("msg") or first.get("cod") or "error")

    summary = {
        "endpoint": "get_events",
        "http_status": response.status_code,
        "success": payload.get("success"),
        "error": payload.get("error"),
        "event_count": event_count,
        "sample_result_keys": sample_keys,
        "auth_ok": not auth_error,
        "note": "Key never logged; response body not persisted in full.",
    }
    if auth_error:
        summary["api_error_msg"] = error_msg
        raise RuntimeError(
            f"API-Tennis smoke failed auth/error envelope: {error_msg}"
        )
    return summary


def write_coverage_notes(path: Path, summary: dict[str, Any] | None, skipped: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if skipped:
        body = """# API-Tennis smoke notes (T0-4)

**Status:** skipped — `tennis_api_key` not set in environment.

## How to run

```bash
# With key in .env (never commit .env):
uv run python -m tennis.ingestion.smoke_api_tennis
```

## Coverage questions for the live trial

- ATP / WTA tournament depth on the trial plan
- Historical fixtures / set-score availability
- Rate limits and daily quota
- Retirement / walkover flags if present

No bulk ingestion until this smoke exits 0 with a real key.
"""
    else:
        assert summary is not None
        body = f"""# API-Tennis smoke notes (T0-4)

**Status:** live smoke succeeded (key present; value not recorded).

## Result summary (redacted)

```json
{json.dumps(summary, indent=2, sort_keys=True)}
```

## Coverage notes (fill after inspecting dashboard / responses)

- ATP / WTA tournament depth on the trial plan: _(fill from get_events / plan)_
- Historical fixtures / set-score availability: _(fill from get_fixtures)_
- Rate limits and daily quota: _(fill from dashboard)_
- Retirement / walkover flags: _(fill from finished fixture statuses)_

**Gate:** no bulk ingestion until owner is satisfied with coverage.
"""
    path.write_text(body, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="API-Tennis trial smoke (T0-4)")
    parser.add_argument(
        "--notes",
        type=Path,
        default=DEFAULT_NOTES_PATH,
        help="Path for coverage notes markdown",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    if not _key_present(settings):
        print("SKIP: tennis_api_key not set — no live API-Tennis call.")
        write_coverage_notes(args.notes, summary=None, skipped=True)
        print(f"Wrote skip notes to {args.notes}")
        return 0

    try:
        summary = run_smoke(settings)
    except RuntimeError as exc:
        # Do not overwrite hand-filled coverage notes on auth failure; print only.
        print(json.dumps({"success": False, "error": str(exc)}, indent=2))
        print(
            "Smoke failed — leaving existing coverage notes unchanged. "
            f"(Expected notes path: {args.notes})"
        )
        return 1

    # Never print secret-bearing structures; summary is already redacted.
    print(json.dumps(summary, indent=2, sort_keys=True))
    write_coverage_notes(args.notes, summary=summary, skipped=False)
    print(f"Wrote coverage notes to {args.notes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
