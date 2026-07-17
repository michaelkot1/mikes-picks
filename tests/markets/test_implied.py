"""Hand-computed fee and implied-probability tests (M4-5)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from markets.implied import (
    break_even_yes_probability,
    combine_1x2,
    kalshi_taker_fee,
    snapshot_implied_yes,
)
from markets.models import MarketSnapshot

UTC = timezone.utc


@pytest.mark.parametrize(
    ("price", "contracts", "expected"),
    [
        # 0.07 * 1 * 0.50 * 0.50 = 0.0175 -> ceil to 0.02
        (Decimal("0.50"), 1, Decimal("0.02")),
        # 0.07 * 1 * 0.30 * 0.70 = 0.0147 -> 0.02
        (Decimal("0.30"), 1, Decimal("0.02")),
        # 0.07 * 1 * 0.99 * 0.01 = 0.000693 -> 0.01
        (Decimal("0.99"), 1, Decimal("0.01")),
        # 0.07 * 1 * 0.10 * 0.90 = 0.0063 -> 0.01
        (Decimal("0.10"), 1, Decimal("0.01")),
        # Endpoints trade fee-free: P*(1-P) = 0.
        (Decimal("0"), 1, Decimal("0.00")),
        (Decimal("1"), 1, Decimal("0.00")),
        # 0.07 * 10 * 0.25 = 0.175 -> 0.18
        (Decimal("0.50"), 10, Decimal("0.18")),
        # 0.07 * 100 * 0.20 * 0.80 = 1.12 exactly -> no rounding up needed
        (Decimal("0.20"), 100, Decimal("1.12")),
    ],
)
def test_kalshi_taker_fee_hand_computed(
    price: Decimal, contracts: int, expected: Decimal
) -> None:
    assert kalshi_taker_fee(price, contracts) == expected


def test_kalshi_taker_fee_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError, match="contracts"):
        kalshi_taker_fee(Decimal("0.50"), 0)
    with pytest.raises(ValueError, match="price"):
        kalshi_taker_fee(Decimal("1.01"))


def test_break_even_yes_probability() -> None:
    # 0.50 ask + 0.02 fee -> must be right more than 52% of the time.
    assert break_even_yes_probability(Decimal("0.50")) == Decimal("0.52")
    # 0.52 ask: fee = ceil(0.07*0.52*0.48 = 0.017472) = 0.02 -> 0.54
    assert break_even_yes_probability(Decimal("0.52")) == Decimal("0.54")


def _snapshot(
    *,
    yes_ask: Decimal | None = None,
    yes_ask_close: Decimal | None = None,
    price_close: Decimal | None = None,
) -> MarketSnapshot:
    at = datetime(2025, 7, 19, 18, 0, tzinfo=UTC)
    return MarketSnapshot(
        market_ticker="KXMLSGAME-25JUL19SEAPOR-SEA",
        period_start_at=at,
        period_end_at=at,
        interval_minutes=0,
        yes_bid_close=None,
        yes_ask_close=yes_ask_close,
        price_open=None,
        price_high=None,
        price_low=None,
        price_close=price_close,
        price_mean=None,
        volume=Decimal("0"),
        open_interest=Decimal("0"),
        raw_payload={},
        yes_ask=yes_ask,
    )


def test_snapshot_implied_yes_prefers_live_ask_then_close_fields() -> None:
    live = _snapshot(yes_ask=Decimal("0.52"), price_close=Decimal("0.10"))
    assert snapshot_implied_yes(live) == Decimal("0.54")

    candle = _snapshot(yes_ask_close=Decimal("0.50"), price_close=Decimal("0.10"))
    assert snapshot_implied_yes(candle) == Decimal("0.52")

    trade_only = _snapshot(price_close=Decimal("0.30"))
    assert snapshot_implied_yes(trade_only) == Decimal("0.32")

    assert snapshot_implied_yes(_snapshot()) is None


def test_combine_1x2_normalizes_full_triple() -> None:
    result = combine_1x2(Decimal("0.50"), Decimal("0.30"), Decimal("0.30"))
    assert result is not None
    home, draw, away = result
    # Sum 1.10 overround divided out.
    assert home == pytest.approx(0.50 / 1.10)
    assert draw == pytest.approx(0.30 / 1.10)
    assert away == pytest.approx(0.30 / 1.10)
    assert home + draw + away == pytest.approx(1.0)


def test_combine_1x2_missing_draw_uses_residual() -> None:
    result = combine_1x2(Decimal("0.45"), None, Decimal("0.35"))
    assert result == pytest.approx((0.45, 0.20, 0.35))


def test_combine_1x2_missing_draw_with_overround_renormalizes_pair() -> None:
    result = combine_1x2(Decimal("0.60"), None, Decimal("0.55"))
    assert result is not None
    home, draw, away = result
    assert draw == 0.0
    assert home == pytest.approx(0.60 / 1.15)
    assert away == pytest.approx(0.55 / 1.15)


def test_combine_1x2_requires_away_market() -> None:
    assert combine_1x2(Decimal("0.50"), Decimal("0.30"), None) is None
