"""M7-2 execute: dry-run never POSTs; live path posts expected ticker/side/count."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from markets.kalshi import KalshiClient
from markets.models import MarketMatchMapping, MarketSnapshot
from signals.edge import compute_board_edge
from signals.entry import EntryPolicy
from signals.execute import (
    ExecuteError,
    OrderRequest,
    order_request_from_entry_signal,
    submit_orders,
)
from signals.models import EdgeObservation, EntrySignal, Prediction
from settings import Settings

UTC = timezone.utc
KICKOFF = datetime(2026, 7, 20, 20, 0, tzinfo=UTC)


def _settings(**overrides: Any) -> Settings:
    base = dict(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="test-secret",
        kalshi_api_key="test-key",
        kalshi_private_key="test-private",
        live_orders=False,
        risk_max_contracts=1,
        risk_max_notional_dollars=10.0,
        risk_kill_switch=False,
    )
    base.update(overrides)
    return Settings(**base)


def _edge(*, ticker: str = "KXMLSGAME-TEST-HOME", price: str = "0.40") -> EdgeObservation:
    return EdgeObservation(
        match_id="m1",
        market_ticker=ticker,
        contract_outcome="home",
        observed_at=KICKOFF - timedelta(hours=2),
        kickoff_at=KICKOFF,
        model_version="test-v1",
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
    assert req.ticker == "KXMLSGAME-TEST-HOME"
    assert req.side == "yes"
    assert req.count == 1
    body = req.to_kalshi_body()
    assert body["ticker"] == "KXMLSGAME-TEST-HOME"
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
        ticker="KXMLSGAME-TEST-HOME",
        side="yes",
        count=1,
        price=Decimal("0.40"),
        client_order_id="dry-1",
    )
    result = submit_orders([req], settings=_settings(live_orders=False), kalshi_client=FakeKalshi())
    assert result["mode"] == "dry_run"
    assert result["live_orders"] is False
    assert result["submitted"] == 0
    assert len(result["orders"]) == 1
    assert result["orders"][0]["ticker"] == "KXMLSGAME-TEST-HOME"
    assert result["orders"][0]["side"] == "yes"
    assert result["orders"][0]["count"] == 1
    assert calls == []


def test_live_orders_posts_expected_ticker_side_count(private_pem: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"order_id": "ord-1", "remaining_count": "1"})

    http = httpx.Client(
        base_url="https://example.test/trade-api/v2",
        transport=httpx.MockTransport(handler),
    )
    client = KalshiClient(
        api_key_id="fake-key",
        private_key_pem=private_pem,
        client=http,
        sleep=lambda _s: None,
        now_ms=lambda: 1752780000000,
    )
    req = OrderRequest(
        ticker="KXMLSGAME-TEST-HOME",
        side="yes",
        count=2,
        price=Decimal("0.35"),
        client_order_id="live-1",
    )
    result = submit_orders(
        [req],
        settings=_settings(live_orders=True, risk_max_contracts=2),
        kalshi_client=client,
    )
    assert result["mode"] == "live"
    assert result["live_orders"] is True
    assert result["submitted"] == 1
    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path.endswith("/portfolio/events/orders")
    payload = json.loads(seen[0].content)
    assert payload["ticker"] == "KXMLSGAME-TEST-HOME"
    assert payload["side"] == "bid"
    assert payload["count"] == "2"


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
            settings=_settings(live_orders=True, risk_kill_switch=True),
            kalshi_client=FakeKalshi(),
        )


def test_board_edge_buy_maps_to_order_request() -> None:
    """BUY via EntryPolicy + compute_board_edge → order request fields."""
    prediction = Prediction(
        match_id="m1",
        model_version="test-v1",
        predicted_at=KICKOFF - timedelta(hours=6),
        kickoff_at=KICKOFF,
        p_home=0.60,
        p_draw=0.20,
        p_away=0.20,
        uncertainty_home=0.02,
    )
    mapping = MarketMatchMapping(
        market_ticker="KXMLSGAME-TEST-HOME",
        mapping_status="mapped",
        series_ticker="KXMLSGAME",
        match_id="m1",
        contract_type="team_win",
        contract_outcome="home",
    )
    quote_at = KICKOFF - timedelta(hours=1)
    snapshot = MarketSnapshot(
        market_ticker="KXMLSGAME-TEST-HOME",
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
    assert req.ticker == "KXMLSGAME-TEST-HOME"
    assert req.side == "yes"
    assert req.count == 1


@pytest.fixture(scope="module")
def private_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
