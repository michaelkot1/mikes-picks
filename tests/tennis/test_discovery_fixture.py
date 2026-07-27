"""Tennis discovery classifier, group-by-event, and fixture artifact (T4-1/T4-5)."""

from __future__ import annotations

import json
from pathlib import Path

from settings import load_settings
from tennis.markets.discovery import (
    EXAMPLE_EVENT_TICKER,
    classify_tennis_contract,
    filter_discovered_for_utc_today,
    group_markets_by_event,
    normalize_discovered_market,
    run_discovery,
)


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
    assert "group-by-event" in artifact["event_ticker_pattern"]["description"].lower() or (
        "group" in artifact["event_ticker_pattern"]["description"].lower()
    )
    assert "ops_today_only_default" in artifact
    assert "secondary_series_oos" in artifact

    text = json.dumps(artifact)
    assert EXAMPLE_EVENT_TICKER in text
    assert "yes_sub_title" in text
    assert "BEGIN RSA" not in text
    assert "PRIVATE KEY" not in text


def test_classify_marks_match_winner_primary() -> None:
    ctype, primary = classify_tennis_contract(
        series_ticker="KXATPMATCH",
        ticker="KXATPMATCH-26JUL26BROMOU-MOU",
        title="Will Corentin Moutet win the Brooksby vs Moutet: Round Of 32 match?",
        yes_sub_title="Corentin Moutet",
    )
    assert ctype == "match_winner"
    assert primary is True


def test_classify_marks_props_and_futures_non_primary() -> None:
    prop_type, prop_primary = classify_tennis_contract(
        series_ticker="KXATPMATCH",
        ticker="KXATPMATCH-26JUL26BROMOU-SET",
        title="Will Moutet win the first set?",
        yes_sub_title="Corentin Moutet",
    )
    assert prop_type == "prop"
    assert prop_primary is False

    fut_type, fut_primary = classify_tennis_contract(
        series_ticker="KXATPOUTRIGHT",
        ticker="KXATPOUTRIGHT-26WIM-ALCARAZ",
        title="Will Alcaraz win the tournament?",
        yes_sub_title="Carlos Alcaraz",
    )
    assert fut_type == "futures"
    assert fut_primary is False


def test_group_markets_by_event() -> None:
    markets = [
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-26JUL26BROMOU-MOU",
                "event_ticker": "KXATPMATCH-26JUL26BROMOU",
                "series_ticker": "KXATPMATCH",
                "title": "Will Corentin Moutet win?",
                "yes_sub_title": "Corentin Moutet",
                "no_sub_title": "Jenson Brooksby",
                "status": "open",
            }
        ),
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-26JUL26BROMOU-BRO",
                "event_ticker": "KXATPMATCH-26JUL26BROMOU",
                "series_ticker": "KXATPMATCH",
                "title": "Will Jenson Brooksby win?",
                "yes_sub_title": "Jenson Brooksby",
                "no_sub_title": "Corentin Moutet",
                "status": "open",
            }
        ),
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-27JUL26GIRHEW-GIR",
                "event_ticker": "KXATPMATCH-27JUL26GIRHEW",
                "series_ticker": "KXATPMATCH",
                "title": "Will Marcos Giron win?",
                "yes_sub_title": "Marcos Giron",
                "no_sub_title": "Pierre-Hugues Herbert",
                "status": "open",
            }
        ),
    ]
    grouped = group_markets_by_event(markets)
    assert list(grouped) == [
        "KXATPMATCH-26JUL26BROMOU",
        "KXATPMATCH-27JUL26GIRHEW",
    ]
    assert len(grouped["KXATPMATCH-26JUL26BROMOU"]) == 2


def test_filter_discovered_today_only_excludes_tomorrow() -> None:
    from datetime import date

    markets = [
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-26JUL26BROMOU-MOU",
                "event_ticker": "KXATPMATCH-26JUL26BROMOU",
                "series_ticker": "KXATPMATCH",
                "title": "Will Moutet win?",
                "yes_sub_title": "Corentin Moutet",
                "no_sub_title": "Jenson Brooksby",
                "status": "open",
            }
        ),
        normalize_discovered_market(
            {
                "ticker": "KXATPMATCH-27JUL26GIRHEW-GIR",
                "event_ticker": "KXATPMATCH-27JUL26GIRHEW",
                "series_ticker": "KXATPMATCH",
                "title": "Will Giron win?",
                "yes_sub_title": "Marcos Giron",
                "no_sub_title": "Pierre-Hugues Herbert",
                "status": "open",
            }
        ),
    ]
    kept = filter_discovered_for_utc_today(markets, today=date(2026, 7, 26))
    assert len(kept) == 1
    assert kept[0].event_ticker == "KXATPMATCH-26JUL26BROMOU"
