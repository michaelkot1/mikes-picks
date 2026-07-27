"""Fixture-based normalize tests for API-Tennis (no live API)."""

from __future__ import annotations

import json
from datetime import date, timezone
from pathlib import Path

from tennis.ingestion.providers.api_tennis import (
    normalize_api_tennis_fixture,
    normalize_api_tennis_standing,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_normalize_finished_atp_singles_set_scores() -> None:
    raw = _load("api_tennis_fixtures_sample.json")["result"][0]
    match = normalize_api_tennis_fixture(raw)
    assert match is not None
    assert match.source_provider == "api_tennis"
    assert match.external_id == "143113"
    assert match.tour == "ATP"
    assert match.season == 2022
    assert match.status == "finished"
    assert match.winner_side == "A"
    assert match.set_scores == [
        {"set": 1, "a": 6, "b": 4},
        {"set": 2, "a": 6, "b": 2},
    ]
    assert match.scheduled_start_at.tzinfo == timezone.utc
    assert match.is_retirement is False


def test_normalize_retired_wta_singles() -> None:
    raw = _load("api_tennis_fixtures_sample.json")["result"][1]
    match = normalize_api_tennis_fixture(raw)
    assert match is not None
    assert match.tour == "WTA"
    assert match.is_retirement is True
    assert match.winner_side == "B"


def test_normalize_challenger_men_singles_maps_to_atp() -> None:
    """Kalshi-scope (T1-6): Challenger singles are ingestible, tour=ATP."""
    raw = _load("api_tennis_fixtures_sample.json")["result"][2]
    match = normalize_api_tennis_fixture(raw)
    assert match is not None
    assert match.tour == "ATP"
    assert match.event_type == "Challenger Men Singles"
    assert match.external_id == "999001"


def test_normalize_skips_itf_singles() -> None:
    raw = {
        "event_key": "888001",
        "event_date": "2022-06-17",
        "event_time": "12:00",
        "event_first_player": "I. Tee",
        "first_player_key": "11",
        "event_second_player": "F. Eff",
        "second_player_key": "12",
        "event_winner": "First Player",
        "event_status": "Finished",
        "event_type_key": "290",
        "event_type_type": "Itf Men Singles",
        "tournament_name": "ITF Example",
        "tournament_key": "1",
        "tournament_season": "2022",
        "scores": [],
    }
    assert normalize_api_tennis_fixture(raw) is None


def test_normalize_standing() -> None:
    raw = _load("api_tennis_standings_sample.json")["result"][0]
    ranking = normalize_api_tennis_standing(raw, as_of_date=date(2022, 6, 20))
    assert ranking is not None
    assert ranking.tour == "WTA"
    assert ranking.rank == 1
    assert ranking.points == 8501
    assert ranking.player.external_player_id == "1910"
    assert ranking.player.country == "Poland"
