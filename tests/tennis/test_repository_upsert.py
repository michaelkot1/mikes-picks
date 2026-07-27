"""Idempotent tennis upsert tests against a fake Supabase client."""

from __future__ import annotations

from datetime import datetime, timezone

from tennis.ingestion.models import NormalizedPlayer, NormalizedTennisMatch
from tennis.ingestion.repository import TennisMatchRepository
from fake_supabase import FakeTennisSupabaseClient


def _sample_match() -> NormalizedTennisMatch:
    return NormalizedTennisMatch(
        source_provider="livetennis",
        external_id="18042",
        season=2026,
        scheduled_start_at=datetime(2026, 7, 18, 14, 0, tzinfo=timezone.utc),
        player_a=NormalizedPlayer(
            source_provider="livetennis",
            external_player_id="101",
            name="C. Alcaraz",
            tour="ATP",
        ),
        player_b=NormalizedPlayer(
            source_provider="livetennis",
            external_player_id="202",
            name="T. Fritz",
            tour="ATP",
        ),
        tournament_name="ATP Washington",
        tour="ATP",
        event_type="ATP Singles",
        status="completed",
        set_scores=[{"set": 1, "a": 6, "b": 4}],
        winner_side="A",
    )


def test_upsert_match_idempotent_on_provider_external_id() -> None:
    client = FakeTennisSupabaseClient()
    repo = TennisMatchRepository(client)
    match = _sample_match()

    first = repo.upsert_matches([match], dry_run=False)
    second = repo.upsert_matches([match], dry_run=False)

    assert first.matches == 1
    assert second.matches == 1
    assert len(client.tables["tennis_matches"]) == 1
    assert len(client.tables["tennis_players"]) == 2
    assert len(client.tables["tennis_player_aliases"]) == 2
    row = client.tables["tennis_matches"][0]
    assert row["source_provider"] == "livetennis"
    assert row["external_id"] == "18042"
    assert row["winner_player_id"] == client.tables["tennis_players"][0]["id"]


def test_dry_run_does_not_write() -> None:
    client = FakeTennisSupabaseClient()
    repo = TennisMatchRepository(client)
    summary = repo.upsert_matches([_sample_match()], dry_run=True)
    assert summary.matches == 1
    assert client.tables["tennis_matches"] == []
