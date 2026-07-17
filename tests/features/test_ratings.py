from __future__ import annotations

from datetime import datetime, timezone

from features.builder import MatchRecord
from features.ratings import build_rating_states

UTC = timezone.utc


def fixture(
    match_id: str,
    kickoff: datetime,
    home: str,
    away: str,
    score: tuple[int, int] | None,
) -> MatchRecord:
    return MatchRecord(
        id=match_id,
        season=2025,
        kickoff_at=kickoff,
        home_team_id=home,
        away_team_id=away,
        status="FT" if score else "NS",
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
    )


def test_rating_reruns_are_deterministic_and_use_only_prior_matches() -> None:
    first = datetime(2025, 3, 1, 20, tzinfo=UTC)
    later = datetime(2025, 3, 8, 20, tzinfo=UTC)
    matches = [
        fixture("m1", first, "A", "B", (2, 0)),
        fixture("m2", later, "A", "C", None),
    ]

    run_one = build_rating_states(matches)
    run_two = build_rating_states(reversed(matches))

    assert run_one == run_two
    pre_first = [state for state in run_one if state.as_of_at < first]
    assert {state.rating for state in pre_first} == {1500.0}
    pre_later_a = next(
        state
        for state in run_one
        if state.team_id == "A" and state.as_of_at < later and state.as_of_at > first
    )
    assert pre_later_a.rating > 1500.0
    assert pre_later_a.games_played == 1
    assert pre_later_a.source_match_id == "m1"


def test_simultaneous_kickoffs_emit_all_pre_match_states_before_updates() -> None:
    kickoff = datetime(2025, 3, 1, 20, tzinfo=UTC)
    matches = [
        fixture("m1", kickoff, "A", "B", (2, 0)),
        fixture("m2", kickoff, "A", "C", (0, 1)),
    ]

    states = build_rating_states(matches)

    assert len(states) == 3
    assert {state.rating for state in states} == {1500.0}
    assert {state.games_played for state in states} == {0}
