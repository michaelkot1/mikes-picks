"""M7-R2 BTTS / main-total line parse and mapping helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from features.builder import MatchRecord
from markets.discovery import DiscoveredMarket
from markets.mapping import MatchRow, TeamAlias, resolve_market
from markets.models import MarketMatchMapping, MarketSnapshot
from markets.props import (
    MAIN_TOTAL_LINE,
    parse_total_line,
    prop_contract_for_market,
    prop_from_mapping,
    select_prop_mappings_for_board,
    summarize_prop_mapping_coverage,
)
from models.poisson import PoissonModel
from signals.entry import EntryPolicy
from signals.props_edge import compute_prop_edge, evaluate_prop_entry

UTC = timezone.utc


def _total_market(suffix: str, title: str) -> DiscoveredMarket:
    return DiscoveredMarket(
        market_ticker=f"KXMLSTOTAL-25JUL19SEAPOR-{suffix}",
        series_ticker="KXMLSTOTAL",
        event_ticker="KXMLSTOTAL-25JUL19SEAPOR",
        title=title,
        yes_sub_title=title.replace("Will ", "").replace("?", ""),
        status="open",
        contract_type="total",
        event_title="Seattle Sounders FC vs Portland Timbers",
    )


def test_parse_total_line_from_title_and_suffix() -> None:
    market = _total_market("3", "Will over 2.5 goals be scored?")
    assert parse_total_line(market) == pytest.approx(2.5)
    assert prop_contract_for_market(market).line == pytest.approx(MAIN_TOTAL_LINE)

    suffix_only = DiscoveredMarket(
        market_ticker="KXMLSTOTAL-25JUL19SEAPOR-4",
        series_ticker="KXMLSTOTAL",
        event_ticker="KXMLSTOTAL-25JUL19SEAPOR",
        title="",
        yes_sub_title="",
        status="open",
        contract_type="total",
    )
    assert parse_total_line(suffix_only) == pytest.approx(3.5)


def test_btts_mapping_gets_prop_note() -> None:
    market = DiscoveredMarket(
        market_ticker="KXMLSBTTS-25JUL19SEAPOR-BTTS",
        series_ticker="KXMLSBTTS",
        event_ticker="KXMLSBTTS-25JUL19SEAPOR",
        title="Will both teams score?",
        yes_sub_title="Both Teams To Score",
        status="open",
        contract_type="btts",
        event_title="Seattle Sounders FC vs Portland Timbers",
    )
    match = MatchRow(
        id="m1",
        kickoff_at=datetime(2025, 7, 19, 19, 30, tzinfo=UTC),
        home_team_id="t-sea",
        away_team_id="t-por",
        status="NS",
    )
    aliases = [
        TeamAlias("t-sea", "Seattle Sounders FC"),
        TeamAlias("t-por", "Portland Timbers"),
    ]
    mapping = resolve_market(market, matches=[match], aliases=aliases)
    assert mapping.mapping_status == "mapped"
    assert mapping.contract_outcome is None
    assert mapping.mapping_note == "prop:btts_yes"
    assert prop_from_mapping(mapping).kind == "btts_yes"


def test_select_main_total_and_coverage() -> None:
    mappings = [
        MarketMatchMapping(
            market_ticker="KXMLSTOTAL-1-3",
            mapping_status="mapped",
            series_ticker="KXMLSTOTAL",
            match_id="m1",
            contract_type="total",
            mapping_note="prop:over:2.5",
        ),
        MarketMatchMapping(
            market_ticker="KXMLSTOTAL-1-5",
            mapping_status="mapped",
            series_ticker="KXMLSTOTAL",
            match_id="m1",
            contract_type="total",
            mapping_note="prop:over:4.5",
        ),
        MarketMatchMapping(
            market_ticker="KXMLSBTTS-1-BTTS",
            mapping_status="mapped",
            series_ticker="KXMLSBTTS",
            match_id="m1",
            contract_type="btts",
            mapping_note="prop:btts_yes",
        ),
        MarketMatchMapping(
            market_ticker="KXMLSBTTS-2-BTTS",
            mapping_status="unmapped",
            series_ticker="KXMLSBTTS",
            contract_type="btts",
        ),
    ]
    selected = select_prop_mappings_for_board(mappings)
    assert {m.market_ticker for m in selected} == {
        "KXMLSTOTAL-1-3",
        "KXMLSBTTS-1-BTTS",
    }
    cov = summarize_prop_mapping_coverage(mappings)
    assert cov["mapped_btts"] == 1
    assert cov["mapped_main_total"] == 1
    assert cov["board_ready"] is True
    assert "KXMLSBTTS-2-BTTS" in cov["unmapped_btts_tickers"]


def test_prop_fee_adjusted_edge() -> None:
    model = PoissonModel()
    # Minimal finished history so strengths exist.
    finished = [
        MatchRecord(
            id=f"f{i}",
            season=2025,
            kickoff_at=datetime(2025, 3, 1, 20, tzinfo=UTC),
            home_team_id="sea",
            away_team_id="por",
            status="FT",
            home_score=2,
            away_score=1,
        )
        for i in range(5)
    ]
    model.fit(finished)
    match = MatchRecord(
        id="m1",
        season=2025,
        kickoff_at=datetime(2025, 7, 19, 19, 30, tzinfo=UTC),
        home_team_id="sea",
        away_team_id="por",
        status="NS",
    )
    mapping = MarketMatchMapping(
        market_ticker="KXMLSBTTS-25JUL19SEAPOR-BTTS",
        mapping_status="mapped",
        series_ticker="KXMLSBTTS",
        match_id="m1",
        contract_type="btts",
        mapping_note="prop:btts_yes",
    )
    at = datetime(2025, 7, 19, 12, 0, tzinfo=UTC)
    snap = MarketSnapshot(
        market_ticker=mapping.market_ticker,
        period_start_at=at,
        period_end_at=at,
        interval_minutes=0,
        yes_bid_close=None,
        yes_ask_close=None,
        price_open=None,
        price_high=None,
        price_low=None,
        price_close=None,
        price_mean=None,
        volume=Decimal("0"),
        open_interest=Decimal("0"),
        raw_payload={},
        match_id="m1",
        yes_ask=Decimal("0.40"),
        yes_bid=Decimal("0.38"),
    )
    edge = compute_prop_edge(
        model=model,
        match=match,
        mapping=mapping,
        snapshot=snap,
        uncertainty=0.02,
    )
    assert edge.prop_label == "btts"
    assert edge.edge == pytest.approx(
        edge.model_probability - float(edge.break_even_probability)
    )
    signal = evaluate_prop_entry(
        edge, EntryPolicy(min_edge=0.0, uncertainty_margin=0.02)
    )
    assert isinstance(signal.should_enter, bool)
