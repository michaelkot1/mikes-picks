"""Tennis backtest CLI (T9-F11) — ``python -m tennis.backtest``.

``set-score`` runs the walk-forward blind test for best-of-3 set-score
models on stored finished matches and prints a metrics summary as JSON.
Results are **not** persisted to Supabase in v1: ``tennis_backtest_runs``
stores binary match-winner runs, and a multiclass scoreline run does not
fit that schema. Use ``--json-out`` to keep a copy under the gitignored
``data/boards/``.

Tests inject a fake Supabase client via ``main(..., client=...)``; without
an injected client the CLI connects using ``.env`` settings.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tennis.backtest.harness import FoldConfig
from tennis.backtest.repository import TennisBacktestRepository
from tennis.backtest.set_score import run_set_score_backtest
from tennis.models.registry import (
    create_set_score_model,
    default_set_score_version,
    list_set_score_versions,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tennis.backtest",
        description=(
            "Chronology-respecting tennis backtests. Offline research only — "
            "no market data, no orders."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    set_score = sub.add_parser(
        "set-score",
        help="walk-forward blind test of best-of-3 set-score models",
    )
    set_score.add_argument("--folds", type=int, default=5)
    set_score.add_argument("--min-train-matches", type=int, default=30)
    set_score.add_argument(
        "--model-version",
        default=default_set_score_version(),
        help=(
            "set-score model_version (default: "
            f"{default_set_score_version()}; known: "
            f"{', '.join(list_set_score_versions())})"
        ),
    )
    set_score.add_argument(
        "--min-prior-matches",
        type=int,
        default=None,
        help=(
            "per-player prior clean matches required to score (model default: 5). "
            "LiveTennis history is thin — lower this to trade coverage for noise."
        ),
    )
    set_score.add_argument(
        "--min-prior-sets",
        type=int,
        default=None,
        help="per-player prior completed sets required to score (model default: 10)",
    )
    set_score.add_argument(
        "--run-key-prefix",
        default=None,
        help="stable run_key prefix (default: UTC now)",
    )
    set_score.add_argument(
        "--json-out",
        default=None,
        help="optional JSON path, e.g. data/boards/set_score.json (gitignored)",
    )
    set_score.add_argument(
        "--include-records",
        action="store_true",
        help="include per-match predictions and outcomes in the JSON payload",
    )
    return parser


def main(argv: list[str] | None = None, *, client: Any = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if client is None:
            from supabase import create_client

            from settings import load_settings

            settings = load_settings()
            client = create_client(
                settings.supabase_url,
                settings.supabase_secret_key.get_secret_value(),
            )
        payload = _run_set_score(args, client)
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(
            f"tennis.backtest {args.command} failed ({type(exc).__name__}: {exc})",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(payload, sort_keys=True, default=str))
    return 0


def _run_set_score(args: argparse.Namespace, client: Any) -> dict[str, Any]:
    version = str(args.model_version)
    matches = TennisBacktestRepository(client).load_finished_matches()
    prefix = args.run_key_prefix or datetime.now(timezone.utc).strftime(
        "tennis-setscore-%Y%m%dT%H%M%SZ"
    )
    run = run_set_score_backtest(
        lambda: create_set_score_model(
            version,
            min_prior_matches=args.min_prior_matches,
            min_prior_sets=args.min_prior_sets,
        ),
        matches,
        run_key=f"{prefix}-{version}",
        config=FoldConfig(
            n_folds=int(args.folds),
            min_train_matches=int(args.min_train_matches),
        ),
    )
    payload = run.to_payload(include_records=bool(args.include_records))
    payload["command"] = "set-score"
    payload["finished_matches_loaded"] = len(matches)
    payload["persisted"] = False
    payload["sufficiency"] = {
        "min_prior_matches": args.min_prior_matches,
        "min_prior_sets": args.min_prior_sets,
    }
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                run.to_payload(include_records=True), sort_keys=True, default=str
            ),
            encoding="utf-8",
        )
        payload["json_out"] = str(target)
    return payload


if __name__ == "__main__":
    raise SystemExit(main())
