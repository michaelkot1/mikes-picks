"""MLS market discovery: enumerate Kalshi series/events/markets for soccer.

Discovery is data-driven: paginate the sports series catalog, keep series
whose ticker or title references MLS, then enumerate their markets. Each
market is classified into a coarse ``contract_type`` used by mapping and
implied-probability code downstream.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from markets.kalshi import KalshiClient

MLS_PATTERN = re.compile(r"\bMLS\b|MAJOR LEAGUE SOCCER", re.IGNORECASE)
_TOTAL_PATTERN = re.compile(
    r"\bTOTAL\b|\bOVER\b|\bUNDER\b|GOALS SCORED|\bO/U\b", re.IGNORECASE
)
_DRAW_PATTERN = re.compile(r"\bDRAW\b|\bTIE\b", re.IGNORECASE)
_WIN_PATTERN = re.compile(r"\bWIN(?:S|NER)?\b|\bBEAT(?:S)?\b", re.IGNORECASE)
_SPREAD_PATTERN = re.compile(r"BY MORE THAN|\bSPREAD\b", re.IGNORECASE)
_BTTS_PATTERN = re.compile(r"BOTH TEAMS", re.IGNORECASE)


@dataclass(frozen=True)
class DiscoveredMarket:
    """One Kalshi market plus enough context to map and classify it."""

    market_ticker: str
    series_ticker: str
    event_ticker: str
    title: str
    yes_sub_title: str
    status: str
    contract_type: str
    close_time: str | None = None
    event_title: str | None = None

    def to_record(self) -> dict[str, Any]:
        return asdict(self)


def classify_contract_type(
    *,
    ticker: str,
    title: str,
    yes_sub_title: str = "",
) -> str:
    """Coarse contract classification from ticker suffix and title text.

    Types observed live (2026-07-17): team_win/draw (KXMLSGAME events carry
    exactly home/away/TIE markets), total (KXMLSTOTAL "over X.5 goals"),
    spread (KXMLSSPREAD "wins by more than X.5"), btts (KXMLSBTTS). Spread
    and BTTS get their own labels so they can never be mistaken for plain
    team-win markets when deriving 1X2 probabilities. Order matters: the
    more specific patterns (btts/spread/total/draw) are checked before the
    broad team-win fallback.
    """
    text = f"{title} {yes_sub_title}"
    suffix = ticker.rsplit("-", 1)[-1].upper() if "-" in ticker else ""
    if _BTTS_PATTERN.search(text) or suffix == "BTTS":
        return "btts"
    if _SPREAD_PATTERN.search(text):
        return "spread"
    if _TOTAL_PATTERN.search(text) or suffix.replace(".", "").isdigit():
        return "total"
    if _DRAW_PATTERN.search(text) or suffix in {"TIE", "DRAW", "T"}:
        return "draw"
    if _WIN_PATTERN.search(text) or (suffix.isalpha() and 2 <= len(suffix) <= 4):
        return "team_win"
    return "unknown"


def discover_mls_series(client: KalshiClient) -> list[dict[str, Any]]:
    """All series in the sports catalog whose ticker/title references MLS."""
    series = client.paginate(
        "/series",
        items_key="series",
        params={"category": "Sports"},
    )
    return [item for item in series if _is_mls(item)]


def discover_mls_markets(
    client: KalshiClient,
    *,
    statuses: tuple[str, ...] = ("open",),
) -> list[DiscoveredMarket]:
    """Enumerate MLS markets across all matching series, one status at a time."""
    discovered: list[DiscoveredMarket] = []
    for series in discover_mls_series(client):
        series_ticker = str(series.get("ticker") or "")
        if not series_ticker:
            continue
        event_titles = _event_titles_by_ticker(client, series_ticker)
        for status in statuses:
            markets = client.paginate(
                "/markets",
                items_key="markets",
                params={"series_ticker": series_ticker, "status": status},
            )
            for market in markets:
                discovered.append(
                    _normalize_market(
                        market,
                        series_ticker=series_ticker,
                        event_titles=event_titles,
                    )
                )
    return discovered


def _event_titles_by_ticker(
    client: KalshiClient,
    series_ticker: str,
) -> dict[str, str]:
    events = client.paginate(
        "/events",
        items_key="events",
        params={"series_ticker": series_ticker},
    )
    return {
        str(event.get("event_ticker")): str(event.get("title") or "")
        for event in events
        if event.get("event_ticker")
    }


def _normalize_market(
    market: dict[str, Any],
    *,
    series_ticker: str,
    event_titles: dict[str, str],
) -> DiscoveredMarket:
    ticker = str(market.get("ticker") or "")
    title = str(market.get("title") or "")
    yes_sub_title = str(market.get("yes_sub_title") or "")
    event_ticker = str(market.get("event_ticker") or "")
    return DiscoveredMarket(
        market_ticker=ticker,
        series_ticker=series_ticker,
        event_ticker=event_ticker,
        title=title,
        yes_sub_title=yes_sub_title,
        status=str(market.get("status") or ""),
        contract_type=classify_contract_type(
            ticker=ticker,
            title=title,
            yes_sub_title=yes_sub_title,
        ),
        close_time=market.get("close_time"),
        event_title=event_titles.get(event_ticker),
    )


def _is_mls(series: dict[str, Any]) -> bool:
    text = f"{series.get('ticker') or ''} {series.get('title') or ''}"
    return bool(MLS_PATTERN.search(text))
