"""Authenticated Kalshi client tests: signing, retries, secret hygiene.

Uses a freshly generated throwaway RSA key — no real credentials.
"""

from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from markets.kalshi import KalshiClient, KalshiError, sign_request

FAKE_KEY_ID = "fake-kalshi-access-key-id-123"
UTC = timezone.utc


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def private_pem(rsa_key: rsa.RSAPrivateKey) -> str:
    return rsa_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def _verify(rsa_key: rsa.RSAPrivateKey, signature_b64: str, message: str) -> None:
    rsa_key.public_key().verify(
        base64.b64decode(signature_b64),
        message.encode("utf-8"),
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.DIGEST_LENGTH,
        ),
        hashes.SHA256(),
    )


def _client(
    handler,
    private_pem: str,
    *,
    sleep=lambda _s: None,
) -> KalshiClient:
    http = httpx.Client(
        base_url="https://example.test/trade-api/v2",
        transport=httpx.MockTransport(handler),
    )
    return KalshiClient(
        api_key_id=FAKE_KEY_ID,
        private_key_pem=private_pem,
        client=http,
        sleep=sleep,
        now_ms=lambda: 1752780000000,
    )


def test_sign_request_headers_verifiable(
    rsa_key: rsa.RSAPrivateKey, private_pem: str
) -> None:
    headers = sign_request(
        FAKE_KEY_ID,
        private_pem,
        1752780000000,
        "GET",
        "/trade-api/v2/portfolio/balance",
    )
    assert headers["KALSHI-ACCESS-KEY"] == FAKE_KEY_ID
    assert headers["KALSHI-ACCESS-TIMESTAMP"] == "1752780000000"
    _verify(
        rsa_key,
        headers["KALSHI-ACCESS-SIGNATURE"],
        "1752780000000GET/trade-api/v2/portfolio/balance",
    )


def test_sign_request_strips_query_string(
    rsa_key: rsa.RSAPrivateKey, private_pem: str
) -> None:
    headers = sign_request(
        FAKE_KEY_ID,
        private_pem,
        1752780000000,
        "get",
        "/trade-api/v2/markets?limit=5&cursor=abc",
    )
    # Signature must cover the bare path only (method uppercased, no query).
    _verify(
        rsa_key,
        headers["KALSHI-ACCESS-SIGNATURE"],
        "1752780000000GET/trade-api/v2/markets",
    )


def test_client_signs_every_request_with_full_prefix(
    rsa_key: rsa.RSAPrivateKey, private_pem: str
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"balance": 1234})

    client = _client(handler, private_pem)
    payload = client.smoke_authenticated()

    assert payload == {"balance": 1234}
    request = seen[0]
    assert request.headers["KALSHI-ACCESS-KEY"] == FAKE_KEY_ID
    _verify(
        rsa_key,
        request.headers["KALSHI-ACCESS-SIGNATURE"],
        "1752780000000GET/trade-api/v2/portfolio/balance",
    )


def test_get_exchange_status_returns_payload(private_pem: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/exchange/status")
        return httpx.Response(
            200,
            json={
                "exchange_active": True,
                "trading_active": False,
                "intra_exchange_transfers_active": True,
            },
        )

    client = _client(handler, private_pem)
    payload = client.get_exchange_status()
    assert payload["exchange_active"] is True
    assert payload["trading_active"] is False


def test_retries_429_with_retry_after_then_succeeds(private_pem: str) -> None:
    calls = {"n": 0}
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(200, json={"balance": 5})

    client = _client(handler, private_pem, sleep=delays.append)
    assert client.smoke_authenticated() == {"balance": 5}
    assert calls["n"] == 2
    assert delays == [3.0]


def test_server_errors_exhaust_bounded_retries(private_pem: str) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    client = _client(handler, private_pem)
    with pytest.raises(KalshiError, match="exhausted retries"):
        client.smoke_authenticated()
    assert calls["n"] == 3


def test_timeouts_exhaust_bounded_retries(private_pem: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("boom", request=request)

    client = _client(handler, private_pem)
    with pytest.raises(KalshiError, match="exhausted retries"):
        client.smoke_authenticated()


def test_client_error_fails_immediately(private_pem: str) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(403)

    client = _client(handler, private_pem)
    with pytest.raises(KalshiError, match="status=403"):
        client.smoke_authenticated()
    assert calls["n"] == 1


def test_errors_and_logs_never_contain_key_material(
    private_pem: str, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client = _client(handler, private_pem)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(KalshiError) as excinfo:
            client.smoke_authenticated()

    key_body = "".join(
        line for line in private_pem.splitlines() if "PRIVATE KEY" not in line
    )
    for secret_fragment in (key_body[:40], FAKE_KEY_ID):
        assert secret_fragment not in str(excinfo.value)
        assert secret_fragment not in caplog.text


def test_invalid_private_key_error_does_not_echo_pem() -> None:
    bogus = "-----BEGIN RSA PRIVATE KEY-----\nnot-a-real-key\n-----END RSA PRIVATE KEY-----"
    with pytest.raises(KalshiError) as excinfo:
        KalshiClient(api_key_id=FAKE_KEY_ID, private_key_pem=bogus)
    assert "not-a-real-key" not in str(excinfo.value)


def test_paginate_follows_cursor(private_pem: str) -> None:
    cursors: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("cursor")
        cursors.append(cursor)
        if cursor is None:
            return httpx.Response(
                200, json={"markets": [{"ticker": "A"}], "cursor": "page2"}
            )
        return httpx.Response(200, json={"markets": [{"ticker": "B"}], "cursor": ""})

    client = _client(handler, private_pem)
    items = client.paginate("/markets", items_key="markets")
    assert [item["ticker"] for item in items] == ["A", "B"]
    assert cursors == [None, "page2"]


def test_fetch_live_snapshot_normalizes_legacy_cents_orderbook(
    private_pem: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orderbook"):
            return httpx.Response(
                200,
                json={
                    "orderbook": {
                        "yes": [[45, 100], [48, 40]],
                        "no": [[50, 60]],
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "market": {
                    "ticker": "KXMLSGAME-25JUL19SEAPOR-SEA",
                    "yes_bid": 48,
                    "yes_ask": 52,
                    "no_bid": 48,
                    "no_ask": 52,
                    "last_price": 49,
                    "volume": 1000,
                    "open_interest": 250,
                    "status": "active",
                }
            },
        )

    client = _client(handler, private_pem)
    observed = datetime(2025, 7, 19, 18, 0, tzinfo=UTC)
    snapshot = client.fetch_live_snapshot(
        "KXMLSGAME-25JUL19SEAPOR-SEA",
        match_id="match-1",
        observed_at=observed,
    )

    assert snapshot.interval_minutes == 0
    assert snapshot.period_start_at == snapshot.period_end_at == observed
    assert snapshot.yes_bid == Decimal("0.48")
    assert snapshot.yes_ask == Decimal("0.52")
    assert snapshot.no_ask == Decimal("0.52")
    assert snapshot.price_close == Decimal("0.49")
    assert snapshot.volume == Decimal("1000")
    assert snapshot.match_id == "match-1"
    assert snapshot.order_book_summary == {
        "yes_levels": 2,
        "yes_depth_contracts": "140",
        "yes_best_bid": "0.48",
        "no_levels": 1,
        "no_depth_contracts": "60",
        "no_best_bid": "0.50",
    }
    record = snapshot.to_record()
    assert record["interval_minutes"] == 0
    assert record["period_start_at"] == record["period_end_at"]


def test_fetch_live_snapshot_prefers_fixed_point_dollars(
    private_pem: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/orderbook"):
            return httpx.Response(
                200,
                json={
                    "orderbook_fp": {
                        "yes_dollars": [["0.6500", "100.00"], ["0.6400", "40"]],
                        "no_dollars": [["0.3400", "60"]],
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "market": {
                    "ticker": "KXMLSGAME-26JUL22SJORL-SJ",
                    "yes_bid_dollars": "0.6500",
                    "yes_ask_dollars": "0.6600",
                    "no_bid_dollars": "0.3400",
                    "no_ask_dollars": "0.3500",
                    "last_price_dollars": "0.6700",
                    "volume_fp": "179.48",
                    "open_interest_fp": "250.00",
                    "status": "active",
                }
            },
        )

    client = _client(handler, private_pem)
    snapshot = client.fetch_live_snapshot("KXMLSGAME-26JUL22SJORL-SJ")
    assert snapshot.yes_bid == Decimal("0.6500")
    assert snapshot.yes_ask == Decimal("0.6600")
    assert snapshot.price_close == Decimal("0.6700")
    assert snapshot.volume == Decimal("179.48")
    assert snapshot.order_book_summary["yes_best_bid"] == "0.6500"
    assert snapshot.order_book_summary["yes_depth_contracts"] == "140.00"


def test_create_order_posts_signed_v2_body(
    rsa_key: rsa.RSAPrivateKey, private_pem: str
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"order_id": "ord-xyz", "remaining_count": "1"})

    client = _client(handler, private_pem)
    body = {
        "ticker": "KXMLSGAME-TEST-HOME",
        "side": "bid",
        "count": "1",
        "price": "0.4000",
        "time_in_force": "good_till_canceled",
        "self_trade_prevention_type": "taker_at_cross",
        "client_order_id": "cid-1",
    }
    payload = client.create_order(body)

    assert payload["order_id"] == "ord-xyz"
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path.endswith("/portfolio/events/orders")
    assert request.headers["KALSHI-ACCESS-KEY"] == FAKE_KEY_ID
    _verify(
        rsa_key,
        request.headers["KALSHI-ACCESS-SIGNATURE"],
        "1752780000000POST/trade-api/v2/portfolio/events/orders",
    )
    import json

    assert json.loads(request.content) == body
