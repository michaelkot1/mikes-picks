"""T7-2/T7-3 tennis execute: dry-run never POSTs; kill + limit guards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from settings import Settings
from tennis.markets.models import TennisMarketMatchMapping
from tennis.signals.edge import compute_board_edge
from tennis.signals.entry import EntryPolicy
from tennis.signals.execute import (
    ExecuteError,
    OrderRequest,
    order_request_from_entry_signal,
    submit_orders,
)
from tennis.signals.models import EdgeObservation, EntrySignal, Prediction
from markets.models import MarketSnapshot

UTC = timezone.utc
KICKOFF = datetime(2026, 7, 19, 19, 30, tzinfo=UTC)


def _settings(**overrides: Any) -> Settings:
    base = dict(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="test-secret",
        kalshi_api_key="test-key",
        kalshi_private_key="test-private",
        live_orders=False,
        tennis_live_orders=False,
        risk_max_contracts=1,
        risk_max_notional_dollars=10.0,
        risk_kill_switch=False,
    )
    base.update(overrides)
    return Settings(**base)


def _edge(*, ticker: str = "KXATPMATCH-TEST-A", price: str = "0.40") -> EdgeObservation:
    return EdgeObservation(
        match_id="m1",
        market_ticker=ticker,
        contract_outcome="player_a",
        observed_at=KICKOFF - timedelta(hours=2),
        kickoff_at=KICKOFF,
        model_version="tennis-elo-career-v1",
        model_probability=0.55,
        model_lower_bound=0.53,
        uncertainty=0.02,
        quote_price=Decimal(price),
        quote_side="yes_ask",
        taker_fee=Decimal("0.02"),
        break_even_probability=Decimal("0.42"),
        edge=0.13,
        conservative_edge=0.11,
    )


def test_order_request_from_buy_signal() -> None:
    signal = EntrySignal(edge=_edge(), should_enter=True, reason="buy")
    req = order_request_from_entry_signal(signal, count=1, client_order_id="cid-1")
    assert req is not None
    assert req.ticker == "KXATPMATCH-TEST-A"
    assert req.side == "yes"
    assert req.count == 1
    body = req.to_kalshi_body()
    assert body["ticker"] == "KXATPMATCH-TEST-A"
    assert body["side"] == "bid"
    assert body["count"] == "1"


def test_order_request_from_pass_is_none() -> None:
    signal = EntrySignal(edge=_edge(), should_enter=False, reason="pass")
    assert order_request_from_entry_signal(signal, count=1) is None


def test_dry_run_never_calls_create_order() -> None:
    calls: list[dict[str, Any]] = []

    class FakeKalshi:
        def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
            calls.append(body)
            return {"order_id": "should-not-happen"}

    req = OrderRequest(
        ticker="KXATPMATCH-TEST-A",
        side="yes",
        count=1,
        price=Decimal("0.40"),
        client_order_id="dry-1",
    )
    result = submit_orders(
        [req],
        settings=_settings(tennis_live_orders=False, live_orders=True),
        kalshi_client=FakeKalshi(),
    )
    assert result["mode"] == "dry_run"
    assert result["tennis_live_orders"] is False
    assert result["live_orders"] is False
    assert result["submitted"] == 0
    assert len(result["orders"]) == 1
    assert result["orders"][0]["ticker"] == "KXATPMATCH-TEST-A"
    assert result["orders"][0]["kalshi_body"]["side"] == "bid"
    assert calls == []


def test_mls_live_orders_true_does_not_enable_tennis_post() -> None:
    """MLS live_orders must never arm tennis create_order."""
    calls: list[dict[str, Any]] = []

    class FakeKalshi:
        def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
            calls.append(body)
            return {"order_id": "nope"}

    req = OrderRequest(
        ticker="T",
        side="yes",
        count=1,
        price=Decimal("0.40"),
        client_order_id="x1",
    )
    result = submit_orders(
        [req],
        settings=_settings(live_orders=True, tennis_live_orders=False),
        kalshi_client=FakeKalshi(),
    )
    assert result["mode"] == "dry_run"
    assert calls == []


def test_live_refused_when_kill_switch() -> None:
    class FakeKalshi:
        def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
            raise AssertionError("must not POST under kill switch")

    req = OrderRequest(
        ticker="T",
        side="yes",
        count=1,
        price=Decimal("0.40"),
        client_order_id="k1",
    )
    with pytest.raises(ExecuteError, match="risk_kill_switch"):
        submit_orders(
            [req],
            settings=_settings(tennis_live_orders=True, risk_kill_switch=True),
            kalshi_client=FakeKalshi(),
        )


def test_live_refused_when_contracts_exceed_max() -> None:
    class FakeKalshi:
        def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
            raise AssertionError("must not POST on limit breach")

    req = OrderRequest(
        ticker="T",
        side="yes",
        count=3,
        price=Decimal("0.40"),
        client_order_id="c1",
    )
    with pytest.raises(ExecuteError, match="risk_max_contracts"):
        submit_orders(
            [req],
            settings=_settings(tennis_live_orders=True, risk_max_contracts=1),
            kalshi_client=FakeKalshi(),
        )


def test_live_refused_when_notional_exceeds_max() -> None:
    class FakeKalshi:
        def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
            raise AssertionError("must not POST on notional breach")

    req = OrderRequest(
        ticker="T",
        side="yes",
        count=2,
        price=Decimal("0.80"),
        client_order_id="n1",
    )
    with pytest.raises(ExecuteError, match="risk_max_notional"):
        submit_orders(
            [req],
            settings=_settings(
                tennis_live_orders=True,
                risk_max_contracts=5,
                risk_max_notional_dollars=1.0,
            ),
            kalshi_client=FakeKalshi(),
        )


def test_live_posts_when_tennis_flag_true() -> None:
    calls: list[dict[str, Any]] = []

    class FakeKalshi:
        def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
            calls.append(body)
            return {"order_id": "ord-1"}

    req = OrderRequest(
        ticker="KXATPMATCH-TEST-A",
        side="yes",
        count=1,
        price=Decimal("0.35"),
        client_order_id="live-1",
    )
    result = submit_orders(
        [req],
        settings=_settings(tennis_live_orders=True, risk_max_contracts=1),
        kalshi_client=FakeKalshi(),
    )
    assert result["mode"] == "live"
    assert result["tennis_live_orders"] is True
    assert result["live_orders"] is False
    assert result["submitted"] == 1
    assert len(calls) == 1
    assert calls[0]["ticker"] == "KXATPMATCH-TEST-A"
    assert calls[0]["side"] == "bid"


def test_board_edge_buy_maps_to_order_request() -> None:
    prediction = Prediction(
        match_id="m1",
        model_version="tennis-elo-career-v1",
        predicted_at=KICKOFF - timedelta(hours=6),
        kickoff_at=KICKOFF,
        p_player_a=0.60,
        p_player_b=0.40,
        uncertainty_player_a=0.02,
    )
    mapping = TennisMarketMatchMapping(
        market_ticker="KXATPMATCH-TEST-A",
        mapping_status="mapped",
        series_ticker="KXATPMATCH",
        match_id="m1",
        contract_type="player_win",
        contract_outcome="player_a",
    )
    quote_at = KICKOFF - timedelta(hours=1)
    snapshot = MarketSnapshot(
        market_ticker="KXATPMATCH-TEST-A",
        period_start_at=quote_at,
        period_end_at=quote_at,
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
    edge = compute_board_edge(
        prediction=prediction,
        mapping=mapping,
        snapshot=snapshot,
        uncertainty=0.02,
    )
    signal = EntryPolicy(min_edge=0.03, uncertainty_margin=0.02).evaluate(edge)
    assert signal.should_enter is True
    req = order_request_from_entry_signal(signal, count=1, client_order_id="b1")
    assert req is not None
    assert req.ticker == "KXATPMATCH-TEST-A"
    assert req.side == "yes"
