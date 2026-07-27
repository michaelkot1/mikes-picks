"""Helpers for listing unmapped Kalshi tennis markets (T8-4).

Flag missing aliases via ``yes_sub_title`` — never invent player IDs.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from tennis.markets.discovery import DiscoveredTennisMarket
from tennis.markets.models import TennisMarketMatchMapping


def list_unmapped_yes_sub_titles(
    markets: Sequence[DiscoveredTennisMarket] | Sequence[Mapping[str, Any]],
    mappings: Sequence[TennisMarketMatchMapping] | Sequence[Mapping[str, Any]],
) -> list[dict[str, str | None]]:
    """Return unmapped/ambiguous rows with ticker + yes_sub_title for remediation.

    Joins mapping status to discovered market subtitles. Does **not** guess
    aliases or player IDs — output is for human alias remediation only.
    """
    by_ticker: dict[str, tuple[str | None, str | None]] = {}
    for market in markets:
        if isinstance(market, DiscoveredTennisMarket):
            ticker = market.market_ticker
            yes_sub = market.yes_sub_title.strip() or None
            no_sub = market.no_sub_title.strip() or None
        else:
            ticker = str(market.get("market_ticker") or "")
            yes_raw = market.get("yes_sub_title")
            no_raw = market.get("no_sub_title")
            yes_sub = str(yes_raw).strip() if yes_raw else None
            no_sub = str(no_raw).strip() if no_raw else None
        if ticker:
            by_ticker[ticker] = (yes_sub, no_sub)

    rows: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for mapping in mappings:
        if isinstance(mapping, TennisMarketMatchMapping):
            status = mapping.mapping_status
            ticker = mapping.market_ticker
            note = mapping.mapping_note
        else:
            status = str(mapping.get("mapping_status") or "")
            ticker = str(mapping.get("market_ticker") or "")
            note = (
                str(mapping["mapping_note"])
                if mapping.get("mapping_note") is not None
                else None
            )
        if status not in {"unmapped", "ambiguous"} or not ticker or ticker in seen:
            continue
        seen.add(ticker)
        yes_sub, no_sub = by_ticker.get(ticker, (None, None))
        rows.append(
            {
                "market_ticker": ticker,
                "mapping_status": status,
                "yes_sub_title": yes_sub,
                "no_sub_title": no_sub,
                "mapping_note": note,
            }
        )
    rows.sort(key=lambda r: (r.get("yes_sub_title") or "", r.get("market_ticker") or ""))
    return rows


def unique_unmapped_yes_sub_titles(
    unmapped_rows: Iterable[Mapping[str, Any]],
) -> list[str]:
    """Distinct non-empty yes_sub_title values needing alias work."""
    names: list[str] = []
    seen: set[str] = set()
    for row in unmapped_rows:
        name = row.get("yes_sub_title")
        if not name:
            continue
        text = str(name).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        names.append(text)
    return names
