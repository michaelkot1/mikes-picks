"""Tests for T8-4 unmapped yes_sub_title listing helpers."""

from __future__ import annotations

from tennis.markets.discovery import DiscoveredTennisMarket
from tennis.markets.models import TennisMarketMatchMapping
from tennis.markets.unmapped import (
    list_unmapped_yes_sub_titles,
    unique_unmapped_yes_sub_titles,
)


def _market(ticker: str, yes: str, no: str = "") -> DiscoveredTennisMarket:
    return DiscoveredTennisMarket(
        market_ticker=ticker,
        event_ticker="KXATPMATCH-26JUL27ABCD",
        series_ticker="KXATPMATCH",
        title="A vs B",
        yes_sub_title=yes,
        no_sub_title=no,
        status="open",
        contract_type="match_winner",
        is_primary=True,
    )


def test_list_unmapped_includes_yes_sub_title() -> None:
    markets = [
        _market("T-A", "Alice", "Bob"),
        _market("T-B", "Carol", "Dave"),
        _market("T-C", "Eve", "Frank"),
    ]
    mappings = [
        TennisMarketMatchMapping(
            market_ticker="T-A",
            mapping_status="mapped",
            match_id="m1",
            contract_outcome="player_a",
        ),
        TennisMarketMatchMapping(
            market_ticker="T-B",
            mapping_status="unmapped",
            mapping_note="no alias for yes_sub_title='Carol'",
        ),
        TennisMarketMatchMapping(
            market_ticker="T-C",
            mapping_status="ambiguous",
            mapping_note="ambiguous yes_sub_title='Eve'",
        ),
    ]
    rows = list_unmapped_yes_sub_titles(markets, mappings)
    assert [r["market_ticker"] for r in rows] == ["T-B", "T-C"]
    assert rows[0]["yes_sub_title"] == "Carol"
    assert rows[0]["no_sub_title"] == "Dave"
    assert rows[1]["yes_sub_title"] == "Eve"
    names = unique_unmapped_yes_sub_titles(rows)
    assert names == ["Carol", "Eve"]


def test_unique_skips_empty_and_duplicates() -> None:
    names = unique_unmapped_yes_sub_titles(
        [
            {"yes_sub_title": "Alice"},
            {"yes_sub_title": "Alice"},
            {"yes_sub_title": ""},
            {"yes_sub_title": None},
            {"yes_sub_title": "Bob"},
        ]
    )
    assert names == ["Alice", "Bob"]
