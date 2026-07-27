"""Pre-match tennis feature builder, leakage, Elo, and retirement policy tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone

import pytest

from tennis.features.builder import (
    RankingRecord,
    TennisMatchRecord,
    build_features,
)
from tennis.features.ratings import build_rating_states
from tennis.features.validation import FeatureLeakageError, validate_feature_rows

UTC = timezone.utc


def match(
    match_id: str,
    day: int,
    player_a: str,
    player_b: str,
    *,
    winner: str | None,
    hour: int = 12,
    surface: str | None = "hard",
    set_scores: list[dict] | None = None,
    is_retirement: bool = False,
    is_walkover: bool = False,
    status: str | None = None,
) -> TennisMatchRecord:
    finished = winner is not None or is_retirement or is_walkover
    return TennisMatchRecord(
        id=match_id,
        season=2026,
        scheduled_start_at=datetime(2026, 7, day, hour, tzinfo=UTC),
        player_a_id=player_a,
        player_b_id=player_b,
        status=status or ("completed" if finished else "scheduled"),
        surface=surface,
        set_scores=set_scores,
        winner_player_id=winner,
        is_retirement=is_retirement,
        is_walkover=is_walkover,
    )


def test_hand_computed_prematch_features() -> None:
    # A beat B 6-4, 6-2 on day 1; C beat A 7-5, 6-3 on day 2; target A vs B day 8.
    fixtures = [
        match(
            "m1",
            1,
            "A",
            "B",
            winner="A",
            set_scores=[{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 2}],
        ),
        match(
            "m2",
            2,
            "C",
            "A",
            winner="C",
            set_scores=[{"set": 1, "a": 7, "b": 5}, {"set": 2, "a": 6, "b": 3}],
        ),
        match("target", 8, "A", "B", winner=None, surface="clay"),
    ]
    rankings = [
        RankingRecord(player_id="A", as_of_date=date(2026, 7, 1), tour="ATP", rank=10),
        RankingRecord(player_id="B", as_of_date=date(2026, 7, 1), tour="ATP", rank=25),
        # Same-day ranking must not leak into July 8 target.
        RankingRecord(player_id="A", as_of_date=date(2026, 7, 8), tour="ATP", rank=1),
    ]

    row = {r.match_id: r for r in build_features(fixtures, rankings)}["target"]

    assert row.surface == "clay"
    assert row.player_a_rank == 10
    assert row.player_b_rank == 25
    assert row.ranking_gap == -15
    assert row.player_a_rest_days == pytest.approx(6.0)
    assert row.player_b_rest_days == pytest.approx(7.0)
    # A: win then loss → 0.5; B: one loss → 0.0
    assert row.player_a_recent_win_rate == pytest.approx(0.5)
    assert row.player_b_recent_win_rate == pytest.approx(0.0)
    assert row.player_a_h2h_wins == 1.0
    assert row.player_b_h2h_wins == 0.0
    assert row.player_a_h2h_win_rate == pytest.approx(1.0)
    # A sets: won 2 of 2 vs B, then 0 of 2 vs C → 2/4 = 0.5
    assert row.player_a_set_win_rate == pytest.approx(0.5)
    # B sets: lost both → 0.0
    assert row.player_b_set_win_rate == pytest.approx(0.0)
    assert row.max_source_start_at == datetime(2026, 7, 2, 12, tzinfo=UTC)
    validate_feature_rows([row], fixtures)


def test_null_ranking_gap_when_rankings_missing() -> None:
    fixtures = [match("target", 8, "A", "B", winner=None)]
    row = build_features(fixtures, rankings=[])[0]
    assert row.player_a_rank is None
    assert row.player_b_rank is None
    assert row.ranking_gap is None


def test_simultaneous_result_cannot_feed_another_feature_row() -> None:
    fixtures = [
        match("finished", 3, "A", "B", winner="A"),
        match("target", 3, "A", "C", winner=None),
    ]
    target = {r.match_id: r for r in build_features(fixtures)}["target"]
    assert target.player_a_recent_win_rate == 0.0
    assert target.max_source_start_at is None


def test_validator_rejects_deliberately_leaked_fixture() -> None:
    fixtures = [match("target", 8, "A", "B", winner=None)]
    valid = build_features(fixtures)[0]
    leaked = replace(valid, as_of_at=fixtures[0].scheduled_start_at)

    with pytest.raises(FeatureLeakageError, match="strictly before match start"):
        validate_feature_rows([leaked], fixtures)


def test_retirement_excluded_from_form_set_win_and_elo() -> None:
    fixtures = [
        match(
            "ret",
            1,
            "A",
            "B",
            winner="B",
            is_retirement=True,
            set_scores=[{"set": 1, "a": 3, "b": 6}],
        ),
        match(
            "wo",
            2,
            "A",
            "C",
            winner="C",
            is_walkover=True,
            set_scores=None,
        ),
        match(
            "clean",
            3,
            "A",
            "D",
            winner="A",
            set_scores=[{"set": 1, "a": 6, "b": 1}, {"set": 2, "a": 6, "b": 2}],
        ),
        match("target", 10, "A", "B", winner=None),
    ]

    row = {r.match_id: r for r in build_features(fixtures)}["target"]
    # Only the clean win counts for form / set-win; retirement + walkover excluded.
    assert row.player_a_recent_win_rate == pytest.approx(1.0)
    assert row.player_a_set_win_rate == pytest.approx(1.0)
    # Rest still sees the most recent finished appearance (clean on day 3).
    assert row.player_a_rest_days == pytest.approx(7.0)

    states = build_rating_states(fixtures)
    target_as_of = fixtures[-1].scheduled_start_at
    pre_target_a = max(
        (
            s
            for s in states
            if s.player_id == "A" and s.as_of_at < target_as_of
        ),
        key=lambda s: s.as_of_at,
    )
    # Only one Elo-eligible match (clean) → games_played == 1
    assert pre_target_a.games_played == 1
    assert pre_target_a.rating != 1500.0
    assert pre_target_a.source_match_id == "clean"


def test_elo_deterministic_and_uses_only_prior_matches() -> None:
    first = datetime(2026, 7, 1, 12, tzinfo=UTC)
    later = datetime(2026, 7, 8, 12, tzinfo=UTC)
    matches = [
        TennisMatchRecord(
            id="m1",
            season=2026,
            scheduled_start_at=first,
            player_a_id="A",
            player_b_id="B",
            status="completed",
            winner_player_id="A",
        ),
        TennisMatchRecord(
            id="m2",
            season=2026,
            scheduled_start_at=later,
            player_a_id="A",
            player_b_id="C",
            status="scheduled",
            winner_player_id=None,
        ),
    ]

    run_one = build_rating_states(matches)
    run_two = build_rating_states(reversed(matches))
    assert run_one == run_two

    pre_first = [s for s in run_one if s.as_of_at < first]
    assert {s.rating for s in pre_first} == {1500.0}

    pre_later_a = next(
        s
        for s in run_one
        if s.player_id == "A" and s.as_of_at < later and s.as_of_at > first
    )
    assert pre_later_a.rating > 1500.0
    assert pre_later_a.games_played == 1
    assert pre_later_a.source_match_id == "m1"
