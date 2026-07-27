"""Kalshi tennis market discovery spike (T0-5).

Lists open markets for ``KXATPMATCH`` / ``KXWTAMATCH`` via ``KalshiClient.paginate``.
Writes ``docs/tennis/m4_market_discovery.json``. When Kalshi credentials are
missing or the live call fails, writes a dry-run / fixture artifact that still
documents the event ticker pattern (e.g. ``KXATPMATCH-26JUL27GIRHEW``).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from markets.kalshi import KalshiClient, KalshiError
from settings import Settings, load_settings

TENNIS_SERIES = ("KXATPMATCH", "KXWTAMATCH")
DEFAULT_ARTIFACT = Path("docs/tennis/m4_market_discovery.json")
EXAMPLE_EVENT_TICKER = "KXATPMATCH-26JUL27GIRHEW"


def _kalshi_creds_present(settings: Settings) -> bool:
    try:
        key = settings.kalshi_api_key.get_secret_value().strip()
        pem = settings.kalshi_private_key.get_secret_value().strip()
    except Exception:
        return False
    return bool(key) and bool(pem) and "BEGIN" in pem


def _summarize_markets(markets: list[dict[str, Any]], *, max_events: int = 5) -> dict[str, Any]:
    by_event: dict[str, list[dict[str, Any]]] = {}
    for market in markets:
        event_ticker = str(market.get("event_ticker") or "")
        if not event_ticker:
            continue
        sample = {
            "ticker": market.get("ticker"),
            "yes_sub_title": market.get("yes_sub_title"),
            "no_sub_title": market.get("no_sub_title"),
            "title": market.get("title"),
            "status": market.get("status"),
        }
        by_event.setdefault(event_ticker, []).append(sample)

    event_tickers = sorted(by_event)
    samples = []
    for event_ticker in event_tickers[:max_events]:
        samples.append(
            {
                "event_ticker": event_ticker,
                "markets": by_event[event_ticker],
            }
        )
    return {
        "market_count": len(markets),
        "event_count": len(event_tickers),
        "sample_events": samples,
        "example_event_pattern": EXAMPLE_EVENT_TICKER,
    }


def discover_series_live(client: KalshiClient, series_ticker: str) -> dict[str, Any]:
    markets = client.paginate(
        "/markets",
        items_key="markets",
        params={"series_ticker": series_ticker, "status": "open"},
    )
    summary = _summarize_markets(markets)
    return {
        "series_ticker": series_ticker,
        "status_filter": "open",
        **summary,
    }


def fetch_open_tennis_markets(settings: Settings) -> list[dict[str, Any]]:
    """Return all open KXATPMATCH / KXWTAMATCH markets (live Kalshi call)."""
    if not _kalshi_creds_present(settings):
        raise ValueError(
            "Kalshi credentials missing or incomplete "
            "(env: KALSHI_API_KEY, KALSHI_PRIVATE_KEY)"
        )
    markets: list[dict[str, Any]] = []
    with KalshiClient(
        api_key_id=settings.kalshi_api_key.get_secret_value(),
        private_key_pem=settings.kalshi_private_key.get_secret_value(),
        base_url=settings.kalshi_api_base_url,
    ) as client:
        for series in TENNIS_SERIES:
            markets.extend(
                client.paginate(
                    "/markets",
                    items_key="markets",
                    params={"series_ticker": series, "status": "open"},
                )
            )
    return markets


def extract_slate_from_markets(
    markets: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """Extract unique player names and event tickers from open tennis markets."""
    player_names: set[str] = set()
    event_tickers: set[str] = set()
    for market in markets:
        event_ticker = str(market.get("event_ticker") or "").strip()
        if event_ticker:
            event_tickers.add(event_ticker)
        for field in ("yes_sub_title", "no_sub_title"):
            name = str(market.get(field) or "").strip()
            if name:
                player_names.add(name)
    return sorted(player_names), sorted(event_tickers)


def fixture_series_block(series_ticker: str) -> dict[str, Any]:
    """Dry-run shape documenting the Kalshi tennis event pattern."""
    if series_ticker == "KXATPMATCH":
        event_ticker = EXAMPLE_EVENT_TICKER
        player_a, player_b = "Giron", "Herbert"
    else:
        event_ticker = "KXWTAMATCH-26JUL27SAMNOS"
        player_a, player_b = "Samsonova", "Noskova"

    return {
        "series_ticker": series_ticker,
        "status_filter": "open",
        "market_count": 2,
        "event_count": 1,
        "sample_events": [
            {
                "event_ticker": event_ticker,
                "markets": [
                    {
                        "ticker": f"{event_ticker}-{player_a[:3].upper()}",
                        "yes_sub_title": player_a,
                        "no_sub_title": player_b,
                        "title": f"{player_a} vs {player_b}",
                        "status": "open",
                    },
                    {
                        "ticker": f"{event_ticker}-{player_b[:3].upper()}",
                        "yes_sub_title": player_b,
                        "no_sub_title": player_a,
                        "title": f"{player_a} vs {player_b}",
                        "status": "open",
                    },
                ],
            }
        ],
        "example_event_pattern": EXAMPLE_EVENT_TICKER,
        "note": (
            "Fixture / dry-run sample — not live Kalshi data. "
            "Player names illustrate yes_sub_title matching; ticker crumbs alone "
            "must not be used to invent names."
        ),
    }


def build_artifact(
    *,
    mode: str,
    series_blocks: list[dict[str, Any]],
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "mode": mode,
        "primary_series": list(TENNIS_SERIES),
        "event_ticker_pattern": {
            "example": EXAMPLE_EVENT_TICKER,
            "description": (
                "series + date token + player abbreviation stem; "
                "markets are per-player under the event. Prefer yes_sub_title "
                "for player names."
            ),
        },
        "series": series_blocks,
        "secrets": "none — artifact must never contain API keys or PEM material",
        "error": error,
    }


def run_discovery(settings: Settings, *, force_fixture: bool = False) -> dict[str, Any]:
    if force_fixture or not _kalshi_creds_present(settings):
        return build_artifact(
            mode="fixture_dry_run",
            series_blocks=[fixture_series_block(s) for s in TENNIS_SERIES],
            error=None if force_fixture else "kalshi credentials missing or incomplete",
        )

    series_blocks: list[dict[str, Any]] = []
    try:
        with KalshiClient(
            api_key_id=settings.kalshi_api_key.get_secret_value(),
            private_key_pem=settings.kalshi_private_key.get_secret_value(),
            base_url=settings.kalshi_api_base_url,
        ) as client:
            for series in TENNIS_SERIES:
                series_blocks.append(discover_series_live(client, series))
        return build_artifact(mode="live", series_blocks=series_blocks)
    except (KalshiError, ValueError, OSError) as exc:
        # Fall back to fixture so the committed artifact still documents the pattern.
        return build_artifact(
            mode="fixture_after_live_error",
            series_blocks=[fixture_series_block(s) for s in TENNIS_SERIES],
            error=type(exc).__name__,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kalshi tennis discovery spike (T0-5)")
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_ARTIFACT,
        help="Artifact JSON path",
    )
    parser.add_argument(
        "--fixture",
        action="store_true",
        help="Force fixture/dry-run artifact (no live Kalshi calls)",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    artifact = run_discovery(settings, force_fixture=args.fixture)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {args.out} mode={artifact['mode']}")
    # Confirm no obvious secret leakage in the serialized artifact.
    text = args.out.read_text(encoding="utf-8")
    for needle in (
        "BEGIN RSA",
        "PRIVATE KEY",
        "kalshi_api_key=",
        "tennis_api_key=",
        "LIVETENNIS_API_KEY=",
        "livetennis_api_key=",
    ):
        if needle in text:
            print(f"ERROR: possible secret material in artifact ({needle})", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
