"""API-Tennis error-envelope handling (no live network)."""

from __future__ import annotations

import httpx
import pytest

from tennis.ingestion.providers.api_tennis import ApiTennisProvider, _raise_if_api_tennis_error


def test_raise_if_api_tennis_error_credentials() -> None:
    with pytest.raises(RuntimeError, match="Wrong login credentials"):
        _raise_if_api_tennis_error(
            {
                "error": "1",
                "result": [{"param": None, "msg": "Wrong login credentials", "cod": 1004}],
            }
        )


def test_provider_fetch_raises_on_credential_envelope() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": "1",
                "result": [{"param": None, "msg": "Wrong login credentials", "cod": 1004}],
            },
        )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    provider = ApiTennisProvider("fake-key", client=client)
    with pytest.raises(RuntimeError, match="Wrong login credentials"):
        from datetime import date

        provider.fetch_matches(date_start=date(2025, 1, 1), date_stop=date(2025, 1, 7))
