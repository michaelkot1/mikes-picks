"""Discovery artifact shape without live Kalshi (T0-5 support)."""

from __future__ import annotations

import json
from pathlib import Path

from settings import load_settings
from tennis.markets.discovery import EXAMPLE_EVENT_TICKER, run_discovery


def test_discovery_fixture_documents_event_pattern(tmp_path: Path) -> None:
    env_file = tmp_path / "disc.env"
    env_file.write_text(
        "\n".join(
            [
                "supabase_url=https://example.supabase.co",
                "supabase_secret_key=secret",
                "kalshi_api_key=key",
                'kalshi_private_key="not-a-real-pem"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    settings = load_settings(_env_file=env_file)
    artifact = run_discovery(settings, force_fixture=True)

    assert artifact["mode"] == "fixture_dry_run"
    assert "KXATPMATCH" in artifact["primary_series"]
    assert "KXWTAMATCH" in artifact["primary_series"]
    assert artifact["event_ticker_pattern"]["example"] == EXAMPLE_EVENT_TICKER

    text = json.dumps(artifact)
    assert EXAMPLE_EVENT_TICKER in text
    assert "yes_sub_title" in text
    assert "BEGIN RSA" not in text
