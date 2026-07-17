"""Run the walk-forward backtest ladder and persist runs to backtest_runs.

``python -m backtest run`` scores every rung (naive frequencies, Elo,
independent Poisson, isotonic-calibrated best base model) on stored matches.
When mapped fee-adjusted market snapshots exist, also scores the market-implied
baseline and attaches model-vs-market edge summaries (M5-1).
Tests inject a fake Supabase client via ``main(..., client=...)``; without an
injected client the CLI connects using ``.env`` settings.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Any, Callable

from backtest.harness import (
    BacktestRun,
    FoldConfig,
    PredictionRecord,
    calibrate_run,
    run_backtest,
)
from backtest.report import format_report, summary_payload
from backtest.repository import BacktestRepository
from models.elo import EloModel
from models.naive import MarketImpliedModel, NaiveFrequencyModel
from models.poisson import PoissonModel


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m backtest")
    parser.add_argument(
        "command",
        choices=("run",),
        help="Backtest all model rungs on stored finished matches",
    )
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--min-train-matches", type=int, default=30)
    parser.add_argument(
        "--run-key-prefix",
        default=None,
        help="Stable prefix for backtest_runs run_key values (default: UTC now)",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Also print the human-readable report to stderr",
    )
    return parser


def main(argv: list[str] | None = None, *, client: Any = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "run":
        return 2
    try:
        if client is None:
            from supabase import create_client

            from settings import load_settings

            settings = load_settings()
            client = create_client(
                settings.supabase_url,
                settings.supabase_secret_key.get_secret_value(),
            )
        repository = BacktestRepository(client)
        matches = repository.load_finished_matches()
        config = FoldConfig(
            n_folds=args.folds,
            min_train_matches=args.min_train_matches,
        )
        prefix = args.run_key_prefix or datetime.now(timezone.utc).strftime(
            "run-%Y%m%dT%H%M%SZ"
        )
        market_factory, market_meta = _market_implied_factory(client, matches)
        runs = run_ladder(
            matches,
            config=config,
            run_key_prefix=prefix,
            market_implied_factory=market_factory,
        )
        for run in runs:
            repository.insert_run(run.to_record())
        summary = summary_payload(runs)
        summary["market_implied_baseline"] = market_meta
        if args.report:
            print(format_report(runs), file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"Backtest failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0


def run_ladder(
    matches: list[Any],
    *,
    config: FoldConfig,
    run_key_prefix: str,
    market_implied_factory: Callable[[], MarketImpliedModel] | None = None,
) -> list[BacktestRun]:
    """Backtest each rung, then calibrate the best base model by log loss."""
    runs = [
        run_backtest(
            NaiveFrequencyModel,
            matches,
            run_key=f"{run_key_prefix}-naive",
            config=config,
        ),
        run_backtest(
            EloModel,
            matches,
            run_key=f"{run_key_prefix}-elo",
            config=config,
            notes="K/home advantage grid-searched on train windows only",
        ),
        run_backtest(
            PoissonModel,
            matches,
            run_key=f"{run_key_prefix}-poisson",
            config=config,
            notes="independent Poisson; Dixon-Coles correction deferred",
        ),
    ]
    if market_implied_factory is not None:
        market_run = run_backtest(
            market_implied_factory,
            matches,
            run_key=f"{run_key_prefix}-market-implied",
            config=config,
            notes="fee-adjusted Kalshi 1X2 from latest pre-kickoff snapshots",
        )
        runs.append(market_run)
        _attach_gap_to_market(runs, market_run)

    best_base = min(
        (run for run in runs if not run.model_version.startswith("market-implied")),
        key=lambda run: run.aggregate.log_loss,
    )
    try:
        runs.append(
            calibrate_run(
                best_base,
                run_key=f"{run_key_prefix}-calibrated",
                notes=(
                    f"isotonic calibration of {best_base.model_version}; "
                    "fit on strictly earlier folds"
                ),
            )
        )
    except ValueError:
        # Too little earlier-fold history to calibrate; base runs still stand.
        pass
    return runs


def _market_implied_factory(
    client: Any,
    matches: list[Any],
) -> tuple[Callable[[], MarketImpliedModel] | None, dict[str, Any]]:
    try:
        from markets.repository import MarketRepository
        from signals.market_baseline import build_implied_by_match
    except ImportError:
        return None, {
            "status": "skipped",
            "reason": MarketImpliedModel.skip_reason,
        }

    markets = MarketRepository(client)
    mappings = markets.load_mapped_1x2_mappings()
    if not mappings:
        return None, {
            "status": "skipped",
            "reason": "no mapped 1X2 markets with contract_outcome",
        }
    snapshots = markets.load_all_snapshots()
    if not snapshots:
        return None, {
            "status": "skipped",
            "reason": "no market snapshots available",
        }
    implied = build_implied_by_match(
        match_kickoffs={match.id: match.kickoff_at for match in matches},
        mappings=mappings,
        snapshots=snapshots,
    )
    if not implied:
        return None, {
            "status": "skipped",
            "reason": "mapped snapshots present but no complete 1X2 vectors",
            "mapped_markets": len(mappings),
            "snapshots": len(snapshots),
        }

    def factory() -> MarketImpliedModel:
        return MarketImpliedModel(implied)

    return factory, {
        "status": "ok",
        "matches_with_quotes": len(implied),
        "mapped_markets": len(mappings),
        "snapshots": len(snapshots),
    }


def _attach_gap_to_market(
    runs: list[BacktestRun],
    market_run: BacktestRun,
) -> None:
    """Attach mean probability gap vs market on shared eval matches."""
    market_by_match = {
        record.match_id: record.probabilities for record in market_run.predictions
    }
    if not market_by_match:
        return
    for run in runs:
        if run.run_key == market_run.run_key:
            continue
        gaps: list[float] = []
        for record in run.predictions:
            market = market_by_match.get(record.match_id)
            if market is None:
                continue
            gaps.append(
                sum(abs(record.probabilities[i] - market[i]) for i in range(3)) / 3.0
            )
        if gaps:
            run.extra_metrics["mean_abs_prob_gap_vs_market"] = sum(gaps) / len(gaps)
            run.extra_metrics["market_overlap_matches"] = len(gaps)
