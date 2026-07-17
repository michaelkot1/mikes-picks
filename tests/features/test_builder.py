from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from features.builder import MatchRecord, build_features
from features.validation import FeatureLeakageError, validate_feature_rows

UTC = timezone.utc


def match(
    match_id: str,
    day: int,
    home: str,
    away: str,
    *,
    score: tuple[int, int] | None,
    hour: int = 20,
) -> MatchRecord:
    return MatchRecord(
        id=match_id,
        season=2025,
        kickoff_at=datetime(2025, 3, day, hour, tzinfo=UTC),
        home_team_id=home,
        away_team_id=away,
        status="finished" if score else "not_started",
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
    )


def test_hand_computed_pregame_features() -> None:
    fixtures = [
        match("m1", 1, "A", "B", score=(2, 0)),
        match("m2", 2, "C", "A", score=(1, 1)),
        match("target", 8, "A", "B", score=None),
    ]

    row = {row.match_id: row for row in build_features(fixtures)}["target"]

    assert row.home_rest_days == pytest.approx(6.0)
    assert row.away_rest_days == pytest.approx(7.0)
    assert row.home_recent_points_per_game == 2.0
    assert row.away_recent_points_per_game == 0.0
    assert row.home_recent_goals_for_per_game == 1.5
    assert row.home_recent_goals_against_per_game == 0.5
    assert row.away_recent_goals_for_per_game == 0.0
    assert row.away_recent_goals_against_per_game == 2.0
    assert row.home_home_points_per_game == 3.0
    assert row.away_away_points_per_game == 0.0
    assert row.home_h2h_points_per_game == 3.0
    assert row.away_h2h_points_per_game == 0.0
    assert row.home_season_phase == pytest.approx(2 / 34)
    assert row.away_season_phase == pytest.approx(1 / 34)
    validate_feature_rows([row], fixtures)


def test_simultaneous_result_cannot_feed_another_feature_row() -> None:
    fixtures = [
        match("finished", 3, "A", "B", score=(5, 0)),
        match("target", 3, "A", "C", score=None),
    ]

    target = {row.match_id: row for row in build_features(fixtures)}["target"]

    assert target.home_recent_points_per_game == 0.0
    assert target.max_source_kickoff_at is None


def test_validator_rejects_deliberately_leaked_fixture() -> None:
    fixtures = [match("target", 8, "A", "B", score=None)]
    valid = build_features(fixtures)[0]
    leaked = replace(valid, as_of_at=fixtures[0].kickoff_at)

    with pytest.raises(FeatureLeakageError, match="strictly before kickoff"):
        validate_feature_rows([leaked], fixtures)
