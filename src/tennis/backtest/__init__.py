"""Walk-forward harness for binary tennis match outcomes."""

from tennis.backtest.harness import (
    BacktestRun,
    Fold,
    FoldConfig,
    PredictionRecord,
    calibrate_run,
    generate_folds,
    run_backtest,
)
from tennis.backtest.metrics import (
    MetricSummary,
    expected_calibration_error,
    summarize,
)
from tennis.backtest.set_loss import (
    SetLossBaselineRun,
    SetLossEvent,
    build_first_set_loss_dataset,
    empirical_comeback_rate,
    first_set_loss_event,
    walk_forward_comeback_baseline,
)

__all__ = [
    "BacktestRun",
    "Fold",
    "FoldConfig",
    "MetricSummary",
    "PredictionRecord",
    "SetLossBaselineRun",
    "SetLossEvent",
    "build_first_set_loss_dataset",
    "calibrate_run",
    "empirical_comeback_rate",
    "expected_calibration_error",
    "first_set_loss_event",
    "generate_folds",
    "run_backtest",
    "summarize",
    "walk_forward_comeback_baseline",
]
