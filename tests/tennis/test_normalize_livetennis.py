"""Fixture-based normalize tests for LiveTennisAPI (no live API)."""

from __future__ import annotations

import json
from datetime import date, timezone
from pathlib import Path

from tennis.ingestion.providers.livetennis import (
    normalize_livetennis_match,
    normalize_livetennis_player_ranking,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_normalize_completed_atp_singles_set_scores() -> None:
    raw = _load("livetennis_matches_sample.json")["data"][0]
    match = normalize_livetennis_match(raw)
    assert match is not None
    assert match.source_provider == "livetennis"
    assert match.external_id == "18042"
    assert match.tour == "ATP"
    assert match.season == 2026
    assert match.status == "completed"
    assert match.winner_side == "A"
    assert match.best_of == 3
    assert match.set_scores == [
        {"set": 1, "a": 6, "b": 4},
        {"set": 2, "a": 6, "b": 2},
    ]
    assert match.scheduled_start_at.tzinfo == timezone.utc
    assert match.is_retirement is False


def test_normalize_retired_wta_singles() -> None:
    raw = _load("livetennis_matches_sample.json")["data"][1]
    match = normalize_livetennis_match(raw)
    assert match is not None
    assert match.tour == "WTA"
    assert match.is_retirement is True
    assert match.winner_side == "B"


def test_normalize_challenger_men_singles_maps_to_atp() -> None:
    """Kalshi-scope (T1-6): Challenger singles are ingestible, tour=ATP."""
    raw = _load("livetennis_matches_sample.json")["data"][2]
    match = normalize_livetennis_match(raw)
    assert match is not None
    assert match.tour == "ATP"
    assert match.event_type == "Challenger Singles"
    assert match.external_id == "19001"


def test_normalize_skips_itf_and_doubles() -> None:
    payload = _load("livetennis_matches_sample.json")["data"]
    assert normalize_livetennis_match(payload[3]) is None  # ITF
    assert normalize_livetennis_match(payload[4]) is None  # doubles


def test_normalize_player_ranking() -> None:
    raw = _load("livetennis_players_sample.json")["data"][0]
    ranking = normalize_livetennis_player_ranking(
        raw, tour="WTA", as_of_date=date(2026, 7, 20)
    )
    assert ranking is not None
    assert ranking.tour == "WTA"
    assert ranking.rank == 1
    assert ranking.points == 8501
    assert ranking.player.external_player_id == "1910"
    assert ranking.player.country == "Poland"
