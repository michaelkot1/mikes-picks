"""Human-readable backtest report across all model rungs (M3-6).

Every number printed here comes from a ``BacktestRun`` whose full payload is
persisted to ``backtest_runs`` — the report is a view, never the source of
truth.
"""

from __future__ import annotations

from backtest.harness import BacktestRun

SINGLE_SEASON_CAVEAT = (
    "Data honesty: only MLS 2025 (~540 finished matches) exists in the "
    "system of record, so these numbers come from within-season expanding "
    "chronological folds. No multi-season claim (e.g. 'beats naive across "
    "seasons') can be made until Bzzoiro exposes 2019-2024 events; the "
    "harness already supports across-season folds when they arrive."
)

MARKET_GAP_CAVEAT = (
    "Gap to market: unknown. The market-implied baseline is a stub until M4 "
    "delivers Kalshi market_snapshots and fee-adjusted implied "
    "probabilities; model-vs-market comparison is deferred to M5-1. Beating "
    "a coin flip or naive frequencies is necessary but not sufficient."
)


def format_report(runs: list[BacktestRun]) -> str:
    """Render Brier / log loss / ECE per fold and season for every rung."""
    if not runs:
        raise ValueError("no runs to report")
    lines: list[str] = ["Backtest report", "=" * 15, ""]
    for run in runs:
        lines.append(f"Model: {run.model_version}  (run_key={run.run_key})")
        lines.append(f"  fold scheme: {run.fold_scheme}")
        aggregate = run.aggregate
        lines.append(
            "  aggregate: "
            f"matches={aggregate.matches} "
            f"brier={aggregate.brier:.4f} "
            f"log_loss={aggregate.log_loss:.4f} "
            f"ece={run.ece:.4f} "
            f"skipped={run.skipped_matches}"
        )
        for season, summary in sorted(run.per_season.items()):
            lines.append(
                f"  season {season}: matches={summary.matches} "
                f"brier={summary.brier:.4f} log_loss={summary.log_loss:.4f}"
            )
        for fold_key, summary in run.per_fold.items():
            lines.append(
                f"    fold {fold_key}: matches={summary.matches} "
                f"brier={summary.brier:.4f} log_loss={summary.log_loss:.4f}"
            )
        if run.notes:
            lines.append(f"  notes: {run.notes}")
        lines.append("")
    lines.append(SINGLE_SEASON_CAVEAT)
    lines.append("")
    lines.append(MARKET_GAP_CAVEAT)
    return "\n".join(lines)


def summary_payload(runs: list[BacktestRun]) -> dict[str, object]:
    """Compact JSON summary keyed by run for CLI stdout."""
    return {
        "runs": [
            {
                "run_key": run.run_key,
                "model_version": run.model_version,
                "fold_scheme": run.fold_scheme,
                "matches": run.aggregate.matches,
                "skipped_matches": run.skipped_matches,
                "brier": run.aggregate.brier,
                "log_loss": run.aggregate.log_loss,
                "ece": run.ece,
            }
            for run in runs
        ],
        "caveats": [SINGLE_SEASON_CAVEAT, MARKET_GAP_CAVEAT],
    }
