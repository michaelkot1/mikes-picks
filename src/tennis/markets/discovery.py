"""Kalshi tennis market discovery (T4-1 / T4-5).

Lists open markets for ``KXATPMATCH`` / ``KXWTAMATCH`` via ``KalshiClient.paginate``.
Writes ``docs/tennis/m4_market_discovery.json``.

**Group-by-event:** each Kalshi tennis match is an *event* (e.g.
``KXATPMATCH-26JUL27GIRHEW``) with typically two binary markets — one YES
contract per player under that event. Discovery summaries and typed
``DiscoveredTennisMarket`` rows always retain ``event_ticker`` so downstream
map/snapshot code can pair both sides.

**Ops vs artifact scope:**
- Discovery JSON may summarize **all** open markets (observability).
- Map / snapshot persistence and CLIs default to **today-only** (UTC event
  date token) via ``filter_markets_for_utc_today`` / ``today_only=True``.

**Secondary series (T4-5):** only ``KXATPMATCH`` / ``KXWTAMATCH`` match-winner
contracts are primary for v1. Futures, props, set markets, and other series
are classified ``is_primary=False`` and left out of mapping. See
``docs/tennis/m4_secondary_series.md``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from markets.kalshi import KalshiClient, KalshiError
from settings import Settings, load_settings

TENNIS_SERIES = ("KXATPMATCH", "KXWTAMATCH")
PRIMARY_SERIES = frozenset(TENNIS_SERIES)
DEFAULT_ARTIFACT = Path("docs/tennis/m4_market_discovery.json")
EXAMPLE_EVENT_TICKER = "KXATPMATCH-26JUL27GIRHEW"

# Event tickers look like KXATPMATCH-26JUL27GIRHEW (YY + MON + DD + stem).
# Live Kalshi uses year-first tokens: 26JUL27 == 2026-07-27 (not DDMMMYY).
_EVENT_DATE_TOKEN_RE = re.compile(
    r"^(?:KXATPMATCH|KXWTAMATCH)-(\d{2}[A-Z]{3}\d{2})",
    re.IGNORECASE,
)
_MONTH_ABBR_TO_NUM = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

_PROP_PATTERN = re.compile(
    r"\bSET\b|\bGAME\b|\bTOTAL\b|\bOVER\b|\bUNDER\b|\bSPREAD\b|"
    r"\bACE\b|\bBREAK\b|\bHANDICAP\b|\bPROP\b",
    re.IGNORECASE,
)
_FUTURES_PATTERN = re.compile(
    r"\bWIN(?:S|NER)? THE (?:TOURNAMENT|TITLE)\b|\bCHAMPION\b|\bOUTRIGHT\b|"
    r"\bFUTURES?\b|\bTO LIFT\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DiscoveredTennisMarket:
    """One Kalshi tennis market plus classification for map/snapshot."""

    market_ticker: str
    series_ticker: str
    event_ticker: str
    title: str
    yes_sub_title: str
    no_sub_title: str
    status: str
    contract_type: str
    is_primary: bool
    close_time: str | None = None

    def to_record(self) -> dict[str, Any]:
        return asdict(self)

    def to_raw_dict(self) -> dict[str, Any]:
        """Shape compatible with slate helpers that expect raw Kalshi fields."""
        return {
            "ticker": self.market_ticker,
            "event_ticker": self.event_ticker,
            "series_ticker": self.series_ticker,
            "title": self.title,
            "yes_sub_title": self.yes_sub_title,
            "no_sub_title": self.no_sub_title,
            "status": self.status,
            "close_time": self.close_time,
        }


def classify_tennis_contract(
    *,
    series_ticker: str,
    ticker: str,
    title: str,
    yes_sub_title: str = "",
) -> tuple[str, bool]:
    """Return ``(contract_type, is_primary)`` for a tennis Kalshi market.

    Primary v1 scope: binary match-winner markets on ``KXATPMATCH`` /
    ``KXWTAMATCH``. Props, futures, and unknown series are non-primary.
    """
    series = (series_ticker or "").strip().upper()
    text = f"{title} {yes_sub_title}"
    if series not in PRIMARY_SERIES:
        if _FUTURES_PATTERN.search(text) or "FUTURE" in series:
            return "futures", False
        if _PROP_PATTERN.search(text):
            return "prop", False
        return "unknown", False
    if _FUTURES_PATTERN.search(text):
        return "futures", False
    if _PROP_PATTERN.search(text):
        return "prop", False
    # Match-winner markets: "Will X win the … match?"
    if re.search(r"\bWIN\b", text, re.IGNORECASE) or yes_sub_title.strip():
        return "match_winner", True
    return "unknown", False


def normalize_discovered_market(
    market: dict[str, Any],
    *,
    series_ticker: str | None = None,
) -> DiscoveredTennisMarket:
    ticker = str(market.get("ticker") or "")
    title = str(market.get("title") or "")
    yes_sub_title = str(market.get("yes_sub_title") or "")
    no_sub_title = str(market.get("no_sub_title") or "")
    event_ticker = str(market.get("event_ticker") or "")
    series = str(
        series_ticker
        or market.get("series_ticker")
        or _series_from_event(event_ticker)
        or ""
    )
    contract_type, is_primary = classify_tennis_contract(
        series_ticker=series,
        ticker=ticker,
        title=title,
        yes_sub_title=yes_sub_title,
    )
    return DiscoveredTennisMarket(
        market_ticker=ticker,
        series_ticker=series,
        event_ticker=event_ticker,
        title=title,
        yes_sub_title=yes_sub_title,
        no_sub_title=no_sub_title,
        status=str(market.get("status") or ""),
        contract_type=contract_type,
        is_primary=is_primary,
        close_time=market.get("close_time"),
    )


def discover_tennis_markets(
    client: KalshiClient,
    *,
    statuses: tuple[str, ...] = ("open",),
    series: tuple[str, ...] = TENNIS_SERIES,
) -> list[DiscoveredTennisMarket]:
    """Paginate primary tennis series and return typed discovered markets.

    Pagination is stable: one series × status at a time via
    ``KalshiClient.paginate`` (cursor-based). Results are grouped logically
    by ``event_ticker`` in summary helpers — see module docstring.
    """
    discovered: list[DiscoveredTennisMarket] = []
    for series_ticker in series:
        for status in statuses:
            markets = client.paginate(
                "/markets",
                items_key="markets",
                params={"series_ticker": series_ticker, "status": status},
            )
            for market in markets:
                discovered.append(
                    normalize_discovered_market(market, series_ticker=series_ticker)
                )
    return discovered


def group_markets_by_event(
    markets: list[DiscoveredTennisMarket],
) -> dict[str, list[DiscoveredTennisMarket]]:
    """Group discovered markets by ``event_ticker`` (stable sorted keys)."""
    by_event: dict[str, list[DiscoveredTennisMarket]] = {}
    for market in markets:
        key = market.event_ticker or ""
        by_event.setdefault(key, []).append(market)
    return {k: by_event[k] for k in sorted(by_event)}


def _series_from_event(event_ticker: str) -> str | None:
    text = (event_ticker or "").upper()
    for series in TENNIS_SERIES:
        if text.startswith(series + "-"):
            return series
    return None


def _kalshi_creds_present(settings: Settings) -> bool:
    try:
        key = settings.kalshi_api_key.get_secret_value().strip()
        pem = settings.kalshi_private_key.get_secret_value().strip()
    except Exception:
        return False
    return bool(key) and bool(pem) and "BEGIN" in pem


def _summarize_markets(markets: list[dict[str, Any]], *, max_events: int = 5) -> dict[str, Any]:
    typed = [normalize_discovered_market(m) for m in markets]
    by_event = group_markets_by_event(typed)
    event_tickers = list(by_event)
    samples = []
    for event_ticker in event_tickers[:max_events]:
        samples.append(
            {
                "event_ticker": event_ticker,
                "markets": [
                    {
                        "ticker": m.market_ticker,
                        "yes_sub_title": m.yes_sub_title,
                        "no_sub_title": m.no_sub_title,
                        "title": m.title,
                        "status": m.status,
                        "contract_type": m.contract_type,
                        "is_primary": m.is_primary,
                    }
                    for m in by_event[event_ticker]
                ],
            }
        )
    primary_count = sum(1 for m in typed if m.is_primary)
    return {
        "market_count": len(markets),
        "event_count": len(event_tickers),
        "primary_market_count": primary_count,
        "non_primary_market_count": len(markets) - primary_count,
        "sample_events": samples,
        "example_event_pattern": EXAMPLE_EVENT_TICKER,
        "group_by_event_note": (
            "Markets are grouped by event_ticker; each match event typically "
            "has two binary YES markets (one per player)."
        ),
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


def parse_kalshi_event_date_token(event_ticker: str) -> date | None:
    """Parse the UTC calendar-date token from a Kalshi tennis event ticker.

    Token shape is ``YY`` + ``MON`` + ``DD`` (year-first).
    Example: ``KXATPMATCH-26JUL27GIRHEW`` → ``date(2026, 7, 27)``.
    ``KXATPMATCH-26JUL26BROMOU`` → ``date(2026, 7, 26)``.
    """
    text = (event_ticker or "").strip().upper()
    match = _EVENT_DATE_TOKEN_RE.match(text)
    if not match:
        return None
    token = match.group(1).upper()
    year = 2000 + int(token[:2])
    month = _MONTH_ABBR_TO_NUM.get(token[2:5])
    day = int(token[5:7])
    if month is None:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def filter_markets_for_utc_today(
    markets: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Keep markets whose event ticker date token equals today's UTC date."""
    target = today or datetime.now(timezone.utc).date()
    kept: list[dict[str, Any]] = []
    for market in markets:
        event_ticker = str(market.get("event_ticker") or "").strip()
        event_date = parse_kalshi_event_date_token(event_ticker)
        if event_date == target:
            kept.append(market)
    return kept


def filter_discovered_for_utc_today(
    markets: list[DiscoveredTennisMarket],
    *,
    today: date | None = None,
) -> list[DiscoveredTennisMarket]:
    """Today-only filter for typed discovery rows (map/snapshot default)."""
    target = today or datetime.now(timezone.utc).date()
    return [
        m
        for m in markets
        if parse_kalshi_event_date_token(m.event_ticker) == target
    ]


def extract_slate_from_markets(
    markets: list[dict[str, Any]],
    *,
    today: date | None = None,
    today_only: bool = True,
) -> tuple[list[str], list[str]]:
    """Extract unique player names and event tickers from open tennis markets.

    When ``today_only`` is True (default), only events whose ticker embeds
    today's **UTC** calendar date (e.g. ``26JUL27`` for 2026-07-27) contribute
    players. History fetch for those players is unchanged elsewhere.
    """
    scoped = (
        filter_markets_for_utc_today(markets, today=today)
        if today_only
        else markets
    )
    player_names: set[str] = set()
    event_tickers: set[str] = set()
    for market in scoped:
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
        "primary_market_count": 2,
        "non_primary_market_count": 0,
        "sample_events": [
            {
                "event_ticker": event_ticker,
                "markets": [
                    {
                        "ticker": f"{event_ticker}-{player_a[:3].upper()}",
                        "yes_sub_title": player_a,
                        "no_sub_title": player_b,
                        "title": f"Will {player_a} win the {player_a} vs {player_b} match?",
                        "status": "open",
                        "contract_type": "match_winner",
                        "is_primary": True,
                    },
                    {
                        "ticker": f"{event_ticker}-{player_b[:3].upper()}",
                        "yes_sub_title": player_b,
                        "no_sub_title": player_a,
                        "title": f"Will {player_b} win the {player_a} vs {player_b} match?",
                        "status": "open",
                        "contract_type": "match_winner",
                        "is_primary": True,
                    },
                ],
            }
        ],
        "example_event_pattern": EXAMPLE_EVENT_TICKER,
        "group_by_event_note": (
            "Markets are grouped by event_ticker; each match event typically "
            "has two binary YES markets (one per player)."
        ),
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
        "secondary_series_oos": (
            "Futures/props and non-KXATPMATCH/KXWTAMATCH series are out of "
            "scope for v1 mapping — see docs/tennis/m4_secondary_series.md"
        ),
        "ops_today_only_default": (
            "Map/snapshot CLIs default to UTC today event-date filter; "
            "this discovery artifact may list all open markets."
        ),
        "event_ticker_pattern": {
            "example": EXAMPLE_EVENT_TICKER,
            "description": (
                "series + date token + player abbreviation stem; "
                "markets are per-player under the event (group-by-event). "
                "Prefer yes_sub_title for player names."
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
    parser = argparse.ArgumentParser(
        description="Kalshi tennis discovery (KXATPMATCH / KXWTAMATCH)"
    )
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
