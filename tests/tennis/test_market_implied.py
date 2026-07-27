"""Tennis fee-aware binary implied probability (T4-4)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from markets.implied import break_even_yes_probability, kalshi_taker_fee
from tennis.markets.implied import FEE_NOTE, binary_implied_player_a_wins
from tennis.markets.models import MarketSnapshot

UTC = timezone.utc


def _snapshot(yes_ask: Decimal) -> MarketSnapshot:
    at = datetime(2026, 7, 26, 18, 0, tzinfo=UTC)
    return MarketSnapshot(
        market_ticker="KXATPMATCH-26JUL26BROMOU-MOU",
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
        yes_ask=yes_ask,
        match_id="match-1",
    )


def test_reuses_general_7pct_fee_math() -> None:
    assert kalshi_taker_fee(Decimal("0.50"), 1) == Decimal("0.02")
    assert break_even_yes_probability(Decimal("0.50")) == Decimal("0.52")
    assert "7%" in FEE_NOTE or "0.07" in FEE_NOTE or "7" in FEE_NOTE
    assert "TENNISMATCH.pdf" in FEE_NOTE


def test_binary_implied_uses_player_a_ask_not_renormalize() -> None:
    player_a = _snapshot(Decimal("0.50"))
    player_b = _snapshot(Decimal("0.60"))
    # v1 rule: fee-adjusted ask on player_a only; player_b ignored.
    assert binary_implied_player_a_wins(player_a, player_b_snapshot=player_b) == Decimal(
        "0.52"
    )
    assert binary_implied_player_a_wins(None) is None
