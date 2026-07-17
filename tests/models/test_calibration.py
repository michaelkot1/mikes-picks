from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backtest.harness import FoldConfig, calibrate_run, run_backtest
from backtest.metrics import expected_calibration_error, summarize
from features.builder import MatchRecord
from models.calibration import fit_outcome_calibrator

UTC = timezone.utc


def match(index: int, score: tuple[int, int]) -> MatchRecord:
    return MatchRecord(
        id=f"m{index:03d}",
        season=2025,
        kickoff_at=datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=index),
        home_team_id="A",
        away_team_id="B",
        status="FT",
        home_score=score[0],
        away_score=score[1],
    )


class OverconfidentModel:
    """Always shouts 90% home even though homes only win 60% of the time."""

    model_version = "overconfident-test-v1"

    def fit(self, train: list[MatchRecord]) -> None:
        del train

    def predict_1x2(self, m: MatchRecord) -> tuple[float, float, float]:
        del m
        return (0.9, 0.05, 0.05)


def sixty_percent_home_series(count: int) -> list[MatchRecord]:
    scores = [(1, 0), (2, 1), (1, 0), (1, 1), (0, 1)]  # 60% home, 20/20 rest
    return [match(index, scores[index % 5]) for index in range(count)]


def test_calibrator_requires_enough_history() -> None:
    assert fit_outcome_calibrator([(0.9, 0.05, 0.05)] * 5, [0] * 5) is None


def test_isotonic_walk_forward_improves_reliability_without_log_loss_blowup() -> None:
    matches = sixty_percent_home_series(100)
    config = FoldConfig(n_folds=3, min_train_matches=10)
    base = run_backtest(OverconfidentModel, matches, run_key="base", config=config)

    calibrated = calibrate_run(base, run_key="cal")

    # Compare on the folds the calibrator actually covered (index >= 1;
    # fold 0 has no earlier predictions to learn from).
    covered = [
        record for record in base.predictions if record.fold_index >= 1
    ]
    base_ece = expected_calibration_error(
        [record.probabilities for record in covered],
        [record.outcome_index for record in covered],
    )
    base_metrics = summarize(
        [record.probabilities for record in covered],
        [record.outcome_index for record in covered],
    )

    assert calibrated.aggregate.matches == len(covered)
    assert calibrated.ece < base_ece
    assert calibrated.aggregate.log_loss < base_metrics.log_loss
    assert calibrated.model_version == "overconfident-test-v1+isotonic-v1"
    for record in calibrated.predictions:
        assert sum(record.probabilities) == pytest.approx(1.0)


def test_calibration_never_sees_its_own_fold() -> None:
    matches = sixty_percent_home_series(100)
    config = FoldConfig(n_folds=3, min_train_matches=10)
    base = run_backtest(OverconfidentModel, matches, run_key="base", config=config)

    calibrated = calibrate_run(base, run_key="cal")

    calibrated_fold_indices = {
        record.fold_index for record in calibrated.predictions
    }
    assert 0 not in calibrated_fold_indices  # fold 0 had no earlier history
    assert calibrated.skipped_matches >= len(
        [record for record in base.predictions if record.fold_index == 0]
    )
