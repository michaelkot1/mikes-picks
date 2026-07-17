"""MLS discovery tests: series filtering, pagination, classification."""

from __future__ import annotations

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from markets.discovery import classify_contract_type, discover_mls_markets
from markets.kalshi import KalshiClient

FAKE_KEY_ID = "fake-kalshi-access-key-id-123"


@pytest.fixture(scope="module")
def private_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


@pytest.mark.parametrize(
    ("ticker", "title", "yes_sub_title", "expected"),
    [
        (
            "KXMLSGAME-25JUL19SEAPOR-SEA",
            "Seattle vs Portland Winner?",
            "Seattle Sounders FC",
            "team_win",
        ),
        (
            "KXMLSGAME-25JUL19SEAPOR-TIE",
            "Will Seattle vs Portland end in a tie?",
            "",
            "draw",
        ),
        (
            "KXMLSTOTAL-25JUL19SEAPOR-3",
            "Seattle vs Portland: 3 or more goals scored?",
            "",
            "total",
        ),
        (
            "KXMLSSPREAD-26JUL22CLTATL-CLT2",
            "Charlotte wins by more than 1.5 goals?",
            "Charlotte wins by more than 1.5 goals",
            "spread",
        ),
        (
            "KXMLSBTTS-26JUL22CLTATL-BTTS",
            "Will both teams score?",
            "Both Teams To Score",
            "btts",
        ),
        ("KXMLSGAME-25JUL19SEAPOR-SEA", "", "", "team_win"),
        ("WEIRD", "Something else entirely", "", "unknown"),
    ],
)
def test_classify_contract_type(
    ticker: str, title: str, yes_sub_title: str, expected: str
) -> None:
    assert (
        classify_contract_type(ticker=ticker, title=title, yes_sub_title=yes_sub_title)
        == expected
    )


def test_discover_filters_mls_series_and_paginates(private_pem: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        cursor = request.url.params.get("cursor")
        if path.endswith("/series"):
            assert request.url.params["category"] == "Sports"
            if cursor is None:
                return httpx.Response(
                    200,
                    json={
                        "series": [
                            {"ticker": "KXNBAGAME", "title": "NBA Game Winner"},
                        ],
                        "cursor": "s2",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "series": [
                        {"ticker": "KXMLSGAME", "title": "MLS Game Winner"},
                    ],
                    "cursor": "",
                },
            )
        if path.endswith("/events"):
            assert request.url.params["series_ticker"] == "KXMLSGAME"
            return httpx.Response(
                200,
                json={
                    "events": [
                        {
                            "event_ticker": "KXMLSGAME-25JUL19SEAPOR",
                            "title": "Seattle Sounders FC vs Portland Timbers",
                        }
                    ],
                    "cursor": "",
                },
            )
        assert path.endswith("/markets")
        assert request.url.params["series_ticker"] == "KXMLSGAME"
        assert request.url.params["status"] == "open"
        if cursor is None:
            return httpx.Response(
                200,
                json={
                    "markets": [
                        {
                            "ticker": "KXMLSGAME-25JUL19SEAPOR-SEA",
                            "event_ticker": "KXMLSGAME-25JUL19SEAPOR",
                            "title": "Seattle vs Portland Winner?",
                            "yes_sub_title": "Seattle Sounders FC",
                            "status": "open",
                            "close_time": "2025-07-19T23:30:00Z",
                        }
                    ],
                    "cursor": "m2",
                },
            )
        return httpx.Response(
            200,
            json={
                "markets": [
                    {
                        "ticker": "KXMLSGAME-25JUL19SEAPOR-TIE",
                        "event_ticker": "KXMLSGAME-25JUL19SEAPOR",
                        "title": "Will Seattle vs Portland end in a tie?",
                        "status": "open",
                    }
                ],
                "cursor": "",
            },
        )

    client = KalshiClient(
        api_key_id=FAKE_KEY_ID,
        private_key_pem=private_pem,
        client=httpx.Client(
            base_url="https://example.test/trade-api/v2",
            transport=httpx.MockTransport(handler),
        ),
        sleep=lambda _s: None,
    )
    markets = discover_mls_markets(client)

    assert [m.market_ticker for m in markets] == [
        "KXMLSGAME-25JUL19SEAPOR-SEA",
        "KXMLSGAME-25JUL19SEAPOR-TIE",
    ]
    assert all(m.series_ticker == "KXMLSGAME" for m in markets)
    assert markets[0].contract_type == "team_win"
    assert markets[1].contract_type == "draw"
    assert markets[0].event_title == "Seattle Sounders FC vs Portland Timbers"
    record = markets[0].to_record()
    assert record["close_time"] == "2025-07-19T23:30:00Z"
