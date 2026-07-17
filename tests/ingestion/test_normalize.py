"""Unit tests for Bzzoiro event normalization."""

from __future__ import annotations

from datetime import timezone

from ingestion.providers.bzzoiro import normalize_bzzoiro_event


def test_normalize_final_match_utc_and_scores(load_fixture) -> None:
    item = load_fixture("bzzoiro_events_page1.json")["results"][0]
    match = normalize_bzzoiro_event(item, season_year=2025)
    assert match is not None
    assert match.external_id == "5452"
    assert match.season == 2025
    assert match.status == "finished"
    assert match.home_score == 3
    assert match.away_score == 1
    assert match.kickoff_at.tzinfo == timezone.utc
    assert match.kickoff_at.isoformat().startswith("2025-12-06T19:30:00")
    assert match.home_team.external_team_id == "293"
    assert match.away_team.name == "Vancouver Whitecaps"
    assert match.venue is None  # list payloads expose venue_id only


def test_normalize_upcoming_null_scores(load_fixture) -> None:
    item = load_fixture("bzzoiro_events_page1.json")["results"][1]
    match = normalize_bzzoiro_event(item, season_year=2025)
    assert match is not None
    assert match.status == "notstarted"
    assert match.home_score is None
    assert match.away_score is None
    # Offset converted to UTC (-05:00 → 01:00Z next day).
    assert match.kickoff_at.hour == 1
    assert match.kickoff_at.day == 4


def test_normalize_postponed_ignores_scores(load_fixture) -> None:
    item = load_fixture("bzzoiro_events_page2.json")["results"][0]
    item = {
        **item,
        "home_score": 0,
        "away_score": 0,
    }
    match = normalize_bzzoiro_event(item, season_year=2025)
    assert match is not None
    assert match.status == "postponed"
    assert match.home_score is None
    assert match.away_score is None


def test_normalize_zulu_timestamp_and_venue_object(load_fixture) -> None:
    item = load_fixture("bzzoiro_events_page2.json")["results"][1]
    match = normalize_bzzoiro_event(item, season_year=2025)
    assert match is not None
    assert match.kickoff_at.tzinfo == timezone.utc
    assert match.kickoff_at.isoformat().startswith("2025-04-08T02:30:00")
    assert match.venue == "Lumen Field"
    assert match.home_score == 2
    assert match.away_score == 0


def test_normalize_skips_incomplete_event() -> None:
    item = {
        "id": None,
        "event_date": "2025-01-01T00:00:00+00:00",
        "status": "notstarted",
        "home_team_id": 1,
        "away_team_id": 2,
        "home_team": "A",
        "away_team": "B",
        "home_score": None,
        "away_score": None,
    }
    assert normalize_bzzoiro_event(item, season_year=2025) is None
