"""Tennis market snapshot idempotency and today-only ops path (T4-2)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from tennis.markets.cli import summarize_map_active
from tennis.markets.discovery import (
    filter_discovered_for_utc_today,
    normalize_discovered_market,
)
from tennis.markets.models import MarketSnapshot, TennisMarketMatchMapping
from tennis.markets.repository import TennisMarketRepository

from fake_supabase import FakeTennisSupabaseClient

UTC = timezone.utc


def _live_snapshot(
    observed_at: datetime,
    *,
    ticker: str = "KXATPMATCH-26JUL26BROMOU-MOU",
    match_id: str | None = "match-1",
) -> MarketSnapshot:
    return MarketSnapshot(
        market_ticker=ticker,
        match_id=match_id,
        period_start_at=observed_at,
        period_end_at=observed_at,
        interval_minutes=0,
        yes_bid_close=None,
        yes_ask_close=None,
        price_open=None,
        price_high=None,
        price_low=None,
        price_close=Decimal("0.49"),
        price_mean=None,
        volume=Decimal("1000"),
        open_interest=Decimal("250"),
        raw_payload={"market": {}, "orderbook": {}},
        yes_bid=Decimal("0.48"),
        yes_ask=Decimal("0.52"),
        no_bid=Decimal("0.48"),
        no_ask=Decimal("0.52"),
        order_book_summary={"yes_levels": 1},
    )


def test_append_live_snapshots_idempotent() -> None:
    client = FakeTennisSupabaseClient()
    repository = TennisMarketRepository(client)
    at = datetime(2026, 7, 26, 18, 0, tzinfo=UTC)

    repository.append_live_snapshots([_live_snapshot(at)])
    repository.append_live_snapshots([_live_snapshot(at)])  # same observation
    repository.append_live_snapshots([_live_snapshot(at + timedelta(minutes=5))])

    rows = client.tables["tennis_market_snapshots"]
    assert len(rows) == 2
    assert rows[0]["interval_minutes"] == 0
    assert rows[0]["period_start_at"] == rows[0]["period_end_at"]
    assert rows[0]["yes_ask"] == "0.52"


def test_upsert_mapping_round_trip() -> None:
    client = FakeTennisSupabaseClient()
    repository = TennisMarketRepository(client)
    mapping = TennisMarketMatchMapping(
        market_ticker="KXATPMATCH-26JUL26BROMOU-MOU",
        series_ticker="KXATPMATCH",
        mapping_status="mapped",
        match_id="match-1",
        contract_type="match_winner",
        contract_outcome="player_a",
    )
    repository.upsert_mappings([mapping])
    rows = client.tables["tennis_market_match_mappings"]
    assert len(rows) == 1
    assert rows[0]["match_id"] == "match-1"
    assert repository.load_mapped_match_id("KXATPMATCH-26JUL26BROMOU-MOU") == "match-1"


def test_map_snapshot_path_excludes_tomorrow_markets() -> None:
    """Frozen today= → tomorrow event tickers never enter the ops filter."""
    today = date(2026, 7, 26)
    markets = [
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-26JUL26BROMOU-MOU",
                "event_ticker": "KXATPMATCH-26JUL26BROMOU",
                "series_ticker": "KXATPMATCH",
                "title": "Will Moutet win?",
                "yes_sub_title": "Corentin Moutet",
                "no_sub_title": "Jenson Brooksby",
                "status": "open",
            }
        ),
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-26JUL27GIRHEW-GIR",
                "event_ticker": "KXATPMATCH-26JUL27GIRHEW",
                "series_ticker": "KXATPMATCH",
                "title": "Will Giron win?",
                "yes_sub_title": "Marcos Giron",
                "no_sub_title": "Pierre-Hugues Herbert",
                "status": "open",
            }
        ),
    ]
    scoped = filter_discovered_for_utc_today(markets, today=today)
    assert [m.market_ticker for m in scoped] == [
        "KXATPMATCH-26JUL26BROMOU-MOU",
    ]
    summary = summarize_map_active(
        scoped,
        [
            TennisMarketMatchMapping(
                market_ticker=scoped[0].market_ticker,
                mapping_status="unmapped",
                series_ticker="KXATPMATCH",
                contract_type="match_winner",
                mapping_note="fixture",
            )
        ],
        today_only=True,
        today=today,
    )
    assert summary["today_only"] is True
    assert summary["today"] == "2026-07-26"
    assert summary["markets_discovered"] == 1
    assert "KXATPMATCH-26JUL27GIRHEW-GIR" not in summary["unmapped_tickers"]
