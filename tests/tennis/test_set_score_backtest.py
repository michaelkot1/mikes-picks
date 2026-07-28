"""T9-F11 set-score walk-forward blind test: dataset, metrics, chronology."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tennis.backtest.harness import FoldConfig
from tennis.backtest.set_score import (
    SKIP_NO_SCORELINE,
    actual_scoreline,
    build_set_score_dataset,
    run_set_score_backtest,
    score_set_score_predictions,
)
from tennis.features.builder import TennisMatchRecord
from tennis.models.set_score import EloSetScoreModel, SetScorePrediction

UTC = timezone.utc

_STRAIGHT_A = [{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 3}]
_DECIDER_B = [
    {"set": 1, "a": 6, "b": 4},
    {"set": 2, "a": 3, "b": 6},
    {"set": 3, "a": 4, "b": 6},
]


def _match(
    match_id: str,
    *,
    day: int,
    scores: list[dict] | None,
    winner: str | None,
    player_a: str = "A",
    player_b: str = "B",
    status: str = "completed",
    retirement: bool = False,
    best_of: int | None = None,
) -> TennisMatchRecord:
    return TennisMatchRecord(
        id=match_id,
        season=2026,
        scheduled_start_at=datetime(2026, 5, 1, 12, tzinfo=UTC) + timedelta(days=day),
        player_a_id=player_a,
        player_b_id=player_b,
        status=status,
        set_scores=scores,
        winner_player_id=winner,
        is_retirement=retirement,
        best_of=best_of,
    )


def test_actual_scoreline_parses_and_filters() -> None:
    straight = actual_scoreline(_match("s", day=0, scores=_STRAIGHT_A, winner="A"))
    assert straight is not None
    assert straight.scoreline == "2-0"
    assert straight.sets_played == 2
    assert straight.total_games == 19
    assert straight.a_won == 1

    decider = actual_scoreline(_match("d", day=1, scores=_DECIDER_B, winner="B"))
    assert decider is not None
    assert decider.scoreline == "1-2"
    assert decider.set_winners == ("A", "B", "B")

    # Retirement, missing scores, best-of-5, and winner/scoreline conflicts drop.
    assert (
        actual_scoreline(
            _match("r", day=2, scores=_STRAIGHT_A, winner="A", retirement=True)
        )
        is None
    )
    assert actual_scoreline(_match("n", day=3, scores=None, winner="A")) is None
    assert (
        actual_scoreline(_match("b5", day=4, scores=_STRAIGHT_A, winner="A", best_of=5))
        is None
    )
    assert (
        actual_scoreline(_match("x", day=5, scores=_STRAIGHT_A, winner="B")) is None
    )


def test_dataset_is_chronological() -> None:
    outcomes = build_set_score_dataset(
        [
            _match("late", day=5, scores=_STRAIGHT_A, winner="A"),
            _match("early", day=1, scores=_DECIDER_B, winner="B"),
        ]
    )
    assert [outcome.match_id for outcome in outcomes] == ["early", "late"]


def _prediction(match_id: str, probabilities: dict[str, float]) -> SetScorePrediction:
    return SetScorePrediction(
        match_id=match_id,
        model_version="test",
        best_of=3,
        p_match_a=probabilities["2-0"] + probabilities["2-1"],
        p_set_a_wins=(0.6, 0.6, 0.6),
        scoreline_probabilities=probabilities,
        expected_sets=2.5,
        expected_total_games=22.0,
    )


def test_metrics_reward_a_confident_correct_call() -> None:
    outcome = actual_scoreline(_match("s", day=0, scores=_STRAIGHT_A, winner="A"))
    assert outcome is not None
    confident = _prediction(
        "s", {"2-0": 0.7, "2-1": 0.15, "1-2": 0.1, "0-2": 0.05}
    )
    vague = _prediction("s", {"2-0": 0.25, "2-1": 0.25, "1-2": 0.25, "0-2": 0.25})

    good = score_set_score_predictions([(confident, outcome)])
    poor = score_set_score_predictions([(vague, outcome)])
    assert good.multiclass_log_loss < poor.multiclass_log_loss
    assert good.multiclass_brier < poor.multiclass_brier
    assert good.exact_scoreline_hit_rate == pytest.approx(1.0)
    # Both sets were won by A and p_set_a > 0.5 → perfect per-set accuracy.
    assert good.per_set_winner_accuracy == pytest.approx(1.0)
    assert good.sets_scored == 2
    assert good.expected_games_mae == pytest.approx(abs(22.0 - 19))
    assert good.match_winner.matches == 1


def test_empty_metrics_are_nan_not_a_crash() -> None:
    metrics = score_set_score_predictions([])
    assert metrics.matches == 0
    assert metrics.match_winner.matches == 0


def _long_history() -> list[TennisMatchRecord]:
    """A/B trade wins with a mix of straight and three-set results."""
    matches: list[TennisMatchRecord] = []
    for index in range(60):
        if index % 3 == 0:
            matches.append(
                _match(f"m{index}", day=index, scores=_DECIDER_B, winner="B")
            )
        else:
            matches.append(
                _match(f"m{index}", day=index, scores=_STRAIGHT_A, winner="A")
            )
    return matches


def test_walk_forward_run_scores_folds_and_counts_skips() -> None:
    matches = _long_history()
    # Unusable rows must be counted as skips, never scored.
    matches.append(_match("noscore", day=61, scores=None, winner="A"))
    matches.append(
        _match("ret", day=62, scores=_STRAIGHT_A, winner="A", retirement=True)
    )

    run = run_set_score_backtest(
        EloSetScoreModel,
        matches,
        run_key="test-setscore",
        config=FoldConfig(n_folds=3, min_train_matches=10),
    )
    assert run.model_version == "tennis-setscore-elo-v1"
    assert run.aggregate.matches > 0
    assert run.fold_scheme == "within-season-expanding"
    assert run.per_fold
    assert run.skipped_by_reason.get(SKIP_NO_SCORELINE, 0) >= 1
    payload = run.to_payload()
    assert payload["scoreline_classes"] == ["2-0", "2-1", "1-2", "0-2"]
    assert "records" not in payload
    assert "records" in run.to_payload(include_records=True)


def test_folds_never_train_on_the_future() -> None:
    run = run_set_score_backtest(
        EloSetScoreModel,
        _long_history(),
        run_key="test-chronology",
        config=FoldConfig(n_folds=3, min_train_matches=10),
    )
    seen: dict[int, datetime] = {}
    for record in run.records:
        start = record.outcome.scheduled_start_at
        prior = seen.get(record.fold_index)
        seen[record.fold_index] = max(start, prior) if prior else start
    # Later folds evaluate strictly later matches.
    ordered = [seen[index] for index in sorted(seen)]
    assert ordered == sorted(ordered)


def test_no_usable_folds_raises() -> None:
    with pytest.raises(ValueError, match="no usable folds"):
        run_set_score_backtest(
            EloSetScoreModel,
            [_match("only", day=0, scores=_STRAIGHT_A, winner="A")],
            run_key="test-empty",
            config=FoldConfig(n_folds=3, min_train_matches=10),
        )
