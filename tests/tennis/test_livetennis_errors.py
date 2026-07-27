"""LiveTennisAPI HTTP error handling (no live network)."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from tennis.ingestion.providers.livetennis import LiveTennisProvider


def test_provider_fetch_raises_on_401() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    provider = LiveTennisProvider("fake-key", client=client)
    with pytest.raises(RuntimeError, match="unauthorized"):
        provider.fetch_matches(date_start=date(2026, 7, 1), date_stop=date(2026, 7, 7))


def test_provider_fetch_raises_on_upgrade_required() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "upgrade_required"})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    provider = LiveTennisProvider("fake-key", client=client)
    with pytest.raises(RuntimeError, match="upgrade_required"):
        provider.fetch_matches(date_start=date(2026, 7, 1), date_stop=date(2026, 7, 7))


def test_provider_fetch_normalizes_history_page() -> None:
    sample = {
        "data": [
            {
                "id": 1,
                "tournament": "ATP Example",
                "surface": "hard",
                "format": "BO3",
                "status": "completed",
                "is_doubles": False,
                "scheduled_time": "2026-07-01T12:00:00Z",
                "players": {
                    "p1": {
                        "id": 10,
                        "name": "A",
                        "tour": "atp",
                        "is_doubles_team": False,
                    },
                    "p2": {
                        "id": 11,
                        "name": "B",
                        "tour": "atp",
                        "is_doubles_team": False,
                    },
                },
                "score": {"games": [[6, 4], [6, 3]]},
                "winner": 1,
            }
        ],
        "meta": {"limit": 200, "offset": 0, "count": 1},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "history/matches" in str(request.url)
        assert request.headers.get("Authorization", "").startswith("Bearer ")
        return httpx.Response(200, json=sample)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    provider = LiveTennisProvider("fake-key", client=client)
    matches = provider.fetch_matches(
        date_start=date(2026, 7, 1), date_stop=date(2026, 7, 7)
    )
    assert len(matches) == 1
    assert matches[0].external_id == "1"
    assert matches[0].winner_side == "A"
