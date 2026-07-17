"""Bzzoiro Sports adapter tests: pagination, retries, errors. No live API."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import pytest

from ingestion.providers.bzzoiro import (
    BzzoiroError,
    BzzoiroProvider,
    DEFAULT_BASE_URL,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
FAKE_KEY = "fake-bzzoiro-key-123"


def _load(name: str):
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def _provider_with_handler(handler) -> BzzoiroProvider:
    transport = httpx.MockTransport(handler)
    client = httpx.Client(
        base_url=DEFAULT_BASE_URL,
        transport=transport,
        headers={"Authorization": f"Token {FAKE_KEY}"},
    )
    return BzzoiroProvider(
        FAKE_KEY,
        client=client,
        sleep=lambda _s: None,
        page_limit=2,
    )


def test_fetch_fixtures_paginates_all_pages() -> None:
    pages = {
        0: _load("bzzoiro_events_page1.json"),
        2: _load("bzzoiro_events_page2.json"),
    }
    requested_offsets: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/leagues/18/seasons/":
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        assert request.url.path == "/api/v2/events/"
        assert request.url.params["league_id"] == "18"
        assert request.url.params["season_id"] == "159"
        assert request.headers.get("Authorization") == f"Token {FAKE_KEY}"
        offset = request.url.params["offset"]
        requested_offsets.append(offset)
        return httpx.Response(200, json=pages[int(offset)])

    provider = _provider_with_handler(handler)
    matches = provider.fetch_fixtures([2025])

    assert requested_offsets == ["0", "2"]
    assert len(matches) == 4
    assert {m.external_id for m in matches} == {"5452", "5401", "5300", "5301"}
    statuses = {m.external_id: m.status for m in matches}
    assert statuses["5452"] == "finished"
    assert statuses["5401"] == "notstarted"
    assert statuses["5300"] == "postponed"


def test_fetch_retries_on_429_then_succeeds() -> None:
    calls = {"n": 0}
    delays: list[float] = []
    page = _load("bzzoiro_events_page2.json")
    page["count"] = 2

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/seasons/"):
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json=page)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(base_url=DEFAULT_BASE_URL, transport=transport)
    provider = BzzoiroProvider(FAKE_KEY, client=client, sleep=delays.append, page_limit=2)

    matches = provider.fetch_fixtures([2025])
    assert calls["n"] == 2
    assert delays == [7.0]
    assert len(matches) == 2


def test_fetch_retries_on_timeout_then_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/seasons/"):
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        raise httpx.ReadTimeout("boom", request=request)

    provider = _provider_with_handler(handler)
    with pytest.raises(BzzoiroError, match="exhausted retries"):
        provider.fetch_fixtures([2025])


def test_fetch_retries_on_server_error_then_raises() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/seasons/"):
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        calls["n"] += 1
        return httpx.Response(503)

    provider = _provider_with_handler(handler)
    with pytest.raises(BzzoiroError, match="exhausted retries"):
        provider.fetch_fixtures([2025])
    assert calls["n"] == 3


def test_fetch_raises_immediately_on_client_error() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/seasons/"):
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        calls["n"] += 1
        return httpx.Response(403)

    provider = _provider_with_handler(handler)
    with pytest.raises(BzzoiroError, match="status=403"):
        provider.fetch_fixtures([2025])
    assert calls["n"] == 1


def test_errors_and_logs_never_contain_api_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/seasons/"):
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        return httpx.Response(500)

    provider = _provider_with_handler(handler)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(BzzoiroError) as excinfo:
            provider.fetch_fixtures([2025])

    assert FAKE_KEY not in str(excinfo.value)
    assert FAKE_KEY not in caplog.text


def test_empty_api_key_rejected() -> None:
    with pytest.raises(ValueError, match="api_key"):
        BzzoiroProvider("   ")


def test_skips_years_without_season_mapping(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/seasons/"):
            return httpx.Response(200, json=_load("bzzoiro_seasons.json"))
        raise AssertionError("events must not be called for unmapped years")

    provider = _provider_with_handler(handler)
    with caplog.at_level(logging.WARNING):
        matches = provider.fetch_fixtures([2019])
    assert matches == []
    assert "No Bzzoiro season_id" in caplog.text
