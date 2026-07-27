"""Idempotent tennis upsert tests against a fake Supabase client."""

from __future__ import annotations

from datetime import datetime, timezone

from tennis.ingestion.models import NormalizedPlayer, NormalizedTennisMatch
from tennis.ingestion.repository import TennisMatchRepository
from fake_supabase import FakeTennisSupabaseClient


def _sample_match() -> NormalizedTennisMatch:
    return NormalizedTennisMatch(
        source_provider="api_tennis",
        external_id="143113",
        season=2022,
        scheduled_start_at=datetime(2022, 6, 17, 1, 5, tzinfo=timezone.utc),
        player_a=NormalizedPlayer(
            source_provider="api_tennis",
            external_player_id="7102",
            name="C. Chidekh",
            tour="ATP",
        ),
        player_b=NormalizedPlayer(
            source_provider="api_tennis",
            external_player_id="12744",
            name="M. Cassone",
            tour="ATP",
        ),
        tournament_name="ATP Example",
        tournament_key="4195",
        tour="ATP",
        event_type="Atp Singles",
        status="finished",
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
    assert row["source_provider"] == "api_tennis"
    assert row["external_id"] == "143113"
    assert row["winner_player_id"] == client.tables["tennis_players"][0]["id"]


def test_dry_run_does_not_write() -> None:
    client = FakeTennisSupabaseClient()
    repo = TennisMatchRepository(client)
    counts = repo.upsert_matches([_sample_match()], dry_run=True)
    assert counts.matches == 1
    assert client.tables["tennis_matches"] == []
    assert client.tables["tennis_players"] == []
