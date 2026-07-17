"""Repository upsert tests: team/alias ordering, idempotency, ambiguity."""

from __future__ import annotations

from datetime import datetime, timezone

from fake_supabase import FakeSupabaseClient
from ingestion.models import NormalizedMatch, NormalizedTeam
from ingestion.repository import MatchRepository


def make_team(external_id: str, name: str) -> NormalizedTeam:
    return NormalizedTeam(
        source_provider="bzzoiro",
        external_team_id=external_id,
        name=name,
    )


def make_match(
    external_id: str,
    *,
    home: NormalizedTeam,
    away: NormalizedTeam,
    season: int = 2024,
    status: str = "FT",
    home_score: int | None = 1,
    away_score: int | None = 0,
    kickoff_at: datetime | None = None,
) -> NormalizedMatch:
    return NormalizedMatch(
        source_provider="bzzoiro",
        external_id=external_id,
        season=season,
        kickoff_at=kickoff_at
        or datetime(2024, 3, 1, 20, 0, tzinfo=timezone.utc),
        home_team=home,
        away_team=away,
        venue="Test Venue",
        status=status,
        home_score=home_score,
        away_score=away_score,
    )


def test_upsert_creates_teams_and_aliases_before_matches() -> None:
    client = FakeSupabaseClient()
    repo = MatchRepository(client)
    home = make_team("1602", "LA Galaxy")
    away = make_team("1616", "Inter Miami")

    counts = repo.upsert_matches([make_match("1", home=home, away=away)])

    assert counts.teams == 2
    assert counts.aliases == 2
    assert counts.matches == 1
    assert len(client.tables["teams"]) == 2
    assert len(client.tables["team_aliases"]) == 2
    assert len(client.tables["matches"]) == 1
    # Each match row references resolved team uuids.
    match_row = client.tables["matches"][0]
    team_ids = {t["id"] for t in client.tables["teams"]}
    assert match_row["home_team_id"] in team_ids
    assert match_row["away_team_id"] in team_ids


def test_duplicate_rerun_updates_scores_without_new_rows() -> None:
    client = FakeSupabaseClient()
    home = make_team("1602", "LA Galaxy")
    away = make_team("1616", "Inter Miami")

    MatchRepository(client).upsert_matches(
        [
            make_match(
                "1",
                home=home,
                away=away,
                status="NS",
                home_score=None,
                away_score=None,
            )
        ]
    )
    assert len(client.tables["matches"]) == 1
    assert client.tables["matches"][0]["status"] == "NS"

    counts = MatchRepository(client).upsert_matches(
        [
            make_match(
                "1",
                home=home,
                away=away,
                status="FT",
                home_score=2,
                away_score=1,
            )
        ]
    )

    assert len(client.tables["matches"]) == 1
    assert len(client.tables["teams"]) == 2
    assert len(client.tables["team_aliases"]) == 2
    assert client.tables["matches"][0]["status"] == "FT"
    assert client.tables["matches"][0]["home_score"] == 2
    assert client.tables["matches"][0]["away_score"] == 1
    assert counts.teams == 0
    assert counts.matches == 1


def test_ambiguous_name_mapping_is_refused() -> None:
    client = FakeSupabaseClient()
    # Pre-seed an alias claiming the display name under a different external id.
    client.tables["teams"].append({"id": "team-pre", "canonical_name": "LA Galaxy"})
    client.tables["team_aliases"].append(
        {
            "team_id": "team-pre",
            "source_provider": "bzzoiro",
            "external_team_id": "9999",
            "name": "LA Galaxy",
        }
    )

    home = make_team("1602", "LA Galaxy")  # same name, different external id
    away = make_team("1616", "Inter Miami")
    counts = MatchRepository(client).upsert_matches(
        [make_match("1", home=home, away=away)]
    )

    assert counts.skipped_ambiguous_teams == 1
    assert counts.matches == 0
    assert client.tables["matches"] == []


def test_dry_run_does_not_write() -> None:
    client = FakeSupabaseClient()
    home = make_team("1602", "LA Galaxy")
    away = make_team("1616", "Inter Miami")
    counts = MatchRepository(client).upsert_matches(
        [make_match("1", home=home, away=away)],
        dry_run=True,
    )

    assert counts.matches == 1
    assert counts.teams == 2
    assert client.tables["teams"] == []
    assert client.tables["team_aliases"] == []
    assert client.tables["matches"] == []


def test_known_external_id_reuses_existing_alias() -> None:
    client = FakeSupabaseClient()
    home = make_team("1602", "LA Galaxy")
    away = make_team("1616", "Inter Miami")
    sounders = make_team("1595", "Seattle Sounders")

    MatchRepository(client).upsert_matches([make_match("1", home=home, away=away)])
    counts = MatchRepository(client).upsert_matches(
        [make_match("2", home=sounders, away=home)]
    )

    assert len(client.tables["teams"]) == 3
    assert len(client.tables["team_aliases"]) == 3
    assert counts.teams == 1  # only Sounders is new; Galaxy reused
    assert counts.matches == 1
    assert len(client.tables["matches"]) == 2
