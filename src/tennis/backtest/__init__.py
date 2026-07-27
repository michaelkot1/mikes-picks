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

__all__ = [
    "BacktestRun",
    "Fold",
    "FoldConfig",
    "MetricSummary",
    "PredictionRecord",
    "calibrate_run",
    "expected_calibration_error",
    "generate_folds",
    "run_backtest",
    "summarize",
]
