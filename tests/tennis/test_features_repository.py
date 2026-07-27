"""TennisFeatureRepository pagination tests against the fake Supabase client."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fake_supabase import FakeTennisSupabaseClient

from tennis.features.repository import TennisFeatureRepository

UTC = timezone.utc


def seed_match_row(index: int) -> dict[str, object]:
    start = datetime(2026, 7, 1, 12, tzinfo=UTC) + timedelta(days=index)
    return {
        "id": f"m{index:03d}",
        "season": 2026,
        "scheduled_start_at": start.isoformat().replace("+00:00", "Z"),
        "player_a_id": "A",
        "player_b_id": "B",
        "status": "completed",
        "surface": "hard",
        "set_scores": [{"set": 1, "a": 6, "b": 4}],
        "winner_player_id": "A",
        "is_retirement": False,
        "is_walkover": False,
    }


def seed_ranking_row(index: int) -> dict[str, object]:
    as_of = date(2026, 1, 1) + timedelta(days=index)
    return {
        "player_id": f"p{index:03d}",
        "as_of_date": as_of.isoformat(),
        "tour": "ATP",
        "rank": index + 1,
        "points": 1000 - index,
    }


def test_load_matches_paginates_past_the_page_size() -> None:
    client = FakeTennisSupabaseClient()
    # Insert out of order to prove ordering comes from the query, not seeding.
    for index in reversed(range(25)):
        client.tables["tennis_matches"].append(seed_match_row(index))

    matches = TennisFeatureRepository(client, page_size=10).load_matches()

    assert len(matches) == 25  # three pages (10 + 10 + 5)
    assert [m.id for m in matches] == [f"m{i:03d}" for i in range(25)]


def test_load_rankings_paginates_past_the_page_size() -> None:
    client = FakeTennisSupabaseClient()
    for index in reversed(range(12)):
        client.tables["tennis_rankings"].append(seed_ranking_row(index))

    rankings = TennisFeatureRepository(client, page_size=5).load_rankings()

    assert len(rankings) == 12  # three pages (5 + 5 + 2)
    assert [r.player_id for r in rankings] == [f"p{i:03d}" for i in range(12)]
