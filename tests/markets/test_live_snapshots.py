"""Live snapshot writer tests: interval-0 records stay append-only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fake_supabase import FakeSupabaseClient

from markets.models import MarketSnapshot
from markets.repository import MarketRepository

UTC = timezone.utc


def _live_snapshot(observed_at: datetime) -> MarketSnapshot:
    return MarketSnapshot(
        market_ticker="KXMLSGAME-25JUL19SEAPOR-SEA",
        match_id="match-1",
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


def test_append_live_snapshots_is_append_only_and_idempotent() -> None:
    client = FakeSupabaseClient()
    repository = MarketRepository(client)
    at = datetime(2025, 7, 19, 18, 0, tzinfo=UTC)

    repository.append_live_snapshots([_live_snapshot(at)])
    repository.append_live_snapshots([_live_snapshot(at)])  # same observation
    repository.append_live_snapshots([_live_snapshot(at + timedelta(minutes=5))])

    rows = client.tables["market_snapshots"]
    assert len(rows) == 2
    assert rows[0]["interval_minutes"] == 0
    assert rows[0]["period_start_at"] == rows[0]["period_end_at"]
    assert rows[0]["yes_ask"] == "0.52"
    assert rows[0]["order_book_summary"] == {"yes_levels": 1}


def test_live_snapshot_rejects_nonzero_width_period() -> None:
    at = datetime(2025, 7, 19, 18, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="zero-width"):
        MarketSnapshot(
            market_ticker="T",
            period_start_at=at - timedelta(minutes=1),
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
        )
