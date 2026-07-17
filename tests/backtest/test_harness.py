from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from backtest.harness import (
    FoldConfig,
    generate_folds,
    run_backtest,
)
from features.builder import MatchRecord

UTC = timezone.utc


def match(
    match_id: str,
    day: int,
    home: str,
    away: str,
    score: tuple[int, int] | None,
    *,
    season: int = 2025,
    hour: int = 20,
) -> MatchRecord:
    return MatchRecord(
        id=match_id,
        season=season,
        kickoff_at=datetime(season, 3, 1, hour, tzinfo=UTC) + timedelta(days=day),
        home_team_id=home,
        away_team_id=away,
        status="FT" if score else "NS",
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
    )


class ConstantModel:
    """Fixed probability vector; the simplest legal OutcomeModel."""

    model_version = "constant-test-v1"

    def __init__(self, probs: tuple[float, float, float] = (0.5, 0.3, 0.2)) -> None:
        self.probs = probs

    def fit(self, train: list[MatchRecord]) -> None:
        del train

    def predict_1x2(self, m: MatchRecord) -> tuple[float, float, float]:
        del m
        return self.probs


def twelve_match_season() -> list[MatchRecord]:
    """Block 0 = train warmup; eval outcomes: 4 home wins, 2 draws, 2 away."""
    scores = [
        (1, 0), (1, 1), (0, 1), (2, 2),  # block 0 (warmup only)
        (1, 0), (2, 1), (3, 0), (2, 0),  # fold 1: all home wins
        (1, 1), (0, 0),                  # fold 2: draws...
        (0, 1), (1, 3),                  # ...and away wins
    ]
    teams = ["A", "B", "C", "D"]
    return [
        match(f"m{i}", i, teams[i % 4], teams[(i + 1) % 4], score)
        for i, score in enumerate(scores)
    ]


CONFIG = FoldConfig(n_folds=2, min_train_matches=4)


def test_constant_model_reproduces_hand_computed_base_rate_metrics() -> None:
    run = run_backtest(
        ConstantModel,
        twelve_match_season(),
        run_key="constant",
        config=CONFIG,
    )

    # Per-match Brier for probs (0.5, 0.3, 0.2):
    #   home win 0.38, draw 0.78, away win 0.98
    assert run.aggregate.matches == 8
    assert run.aggregate.brier == pytest.approx(
        (4 * 0.38 + 2 * 0.78 + 2 * 0.98) / 8
    )
    assert run.aggregate.log_loss == pytest.approx(
        -(4 * math.log(0.5) + 2 * math.log(0.3) + 2 * math.log(0.2)) / 8
    )
    assert run.per_fold["2025-fold-1"].brier == pytest.approx(0.38)
    assert run.per_fold["2025-fold-2"].brier == pytest.approx(
        (2 * 0.78 + 2 * 0.98) / 4
    )
    assert run.per_season["2025"].matches == 8
    assert run.skipped_matches == 0


def test_within_season_folds_are_chronological_and_expanding() -> None:
    folds = generate_folds(twelve_match_season(), config=CONFIG)

    assert [fold.key for fold in folds] == ["2025-fold-1", "2025-fold-2"]
    previous_ids: set[str] = set()
    for fold in folds:
        max_train = max(m.kickoff_at for m in fold.train)
        min_eval = min(m.kickoff_at for m in fold.eval_matches)
        assert max_train < min_eval
        assert {m.id for m in fold.train} >= previous_ids
        assert {m.id for m in fold.train}.isdisjoint(
            {m.id for m in fold.eval_matches}
        )
        previous_ids = {m.id for m in fold.train} | {
            m.id for m in fold.eval_matches
        }
    # Expanding window: fold 2 trains on fold 1's train plus its eval block.
    assert {m.id for m in folds[1].train} == {f"m{i}" for i in range(8)}


def test_simultaneous_kickoffs_never_straddle_a_fold_boundary() -> None:
    matches = [
        match(f"m{i}", i, "A", "B", (1, 0)) for i in range(4)
    ] + [
        # Two matches share the exact boundary kickoff.
        match("m4", 4, "A", "C", (1, 0)),
        match("m5", 4, "B", "D", (0, 1)),
    ] + [
        match(f"m{i}", i, "C", "D", (1, 1)) for i in range(6, 10)
    ]

    folds = generate_folds(matches, config=FoldConfig(n_folds=1, min_train_matches=2))

    for fold in folds:
        train_kickoffs = {m.kickoff_at for m in fold.train}
        eval_kickoffs = {m.kickoff_at for m in fold.eval_matches}
        assert train_kickoffs.isdisjoint(eval_kickoffs)


def test_multi_season_folds_train_only_on_strictly_earlier_seasons() -> None:
    matches = [
        match(f"s{season}m{i}", i, "A", "B", (1, 0), season=season)
        for season in (2024, 2025, 2026)
        for i in range(6)
    ]

    folds = generate_folds(matches, config=FoldConfig(min_train_matches=6))

    assert [fold.key for fold in folds] == ["season-2025", "season-2026"]
    assert {m.season for m in folds[0].train} == {2024}
    assert {m.season for m in folds[0].eval_matches} == {2025}
    assert {m.season for m in folds[1].train} == {2024, 2025}


def test_backtest_is_deterministic_and_input_order_independent() -> None:
    from models.naive import NaiveFrequencyModel

    matches = twelve_match_season()
    created = datetime(2026, 7, 17, tzinfo=UTC)

    first = run_backtest(
        NaiveFrequencyModel, matches, run_key="d", config=CONFIG, created_at=created
    )
    second = run_backtest(
        NaiveFrequencyModel,
        list(reversed(matches)),
        run_key="d",
        config=CONFIG,
        created_at=created,
    )

    assert first.to_record() == second.to_record()


def test_all_batch_predictions_happen_before_any_batch_result_is_observed() -> None:
    events: list[tuple[str, str]] = []

    class RecordingModel(ConstantModel):
        def predict_1x2(self, m: MatchRecord) -> tuple[float, float, float]:
            events.append(("predict", m.id))
            return self.probs

        def observe(self, m: MatchRecord) -> None:
            events.append(("observe", m.id))

    matches = [match(f"m{i}", i, "A", "B", (1, 0)) for i in range(4)] + [
        match("e1", 10, "A", "C", (1, 0)),
        match("e2", 10, "B", "D", (0, 1)),  # same kickoff as e1
    ]

    run_backtest(
        RecordingModel,
        matches,
        run_key="order",
        config=FoldConfig(n_folds=1, min_train_matches=2),
    )

    batch_events = [event for event in events if event[1] in {"e1", "e2"}]
    assert [kind for kind, _ in batch_events] == [
        "predict",
        "predict",
        "observe",
        "observe",
    ]


def test_none_predictions_are_counted_as_skipped_not_scored() -> None:
    class SometimesNoneModel(ConstantModel):
        def predict_1x2(self, m: MatchRecord):
            return None if m.id == "m5" else self.probs

    run = run_backtest(
        SometimesNoneModel,
        twelve_match_season(),
        run_key="skips",
        config=CONFIG,
    )

    assert run.skipped_matches == 1
    assert run.aggregate.matches == 7
