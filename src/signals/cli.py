"""Signals CLI: edge computation and paper simulation. No live order placement."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from features.builder import MatchRecord
from markets.repository import MarketRepository
from signals.edge import edges_for_snapshots, model_vs_market_metrics
from signals.entry import EntryPolicy
from signals.models import Prediction
from signals.paper import PaperConfig, PaperSimulator
from signals.report import build_paper_report
from signals.repository import SignalRepository
from signals.uncertainty import UncertaintyPolicy, attach_prediction_uncertainty
from settings import Settings, load_settings

# Explicitly absent: any Kalshi order / portfolio mutation endpoints.
_FORBIDDEN_ORDER_HINTS = ("create_order", "place_order", "cancel_order", "/portfolio/orders")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m signals",
        description=(
            "Edge computation and paper trading. "
            "Does not place live Kalshi orders."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    edges = sub.add_parser(
        "edges",
        help="compute and optionally persist model-vs-market edges",
    )
    edges.add_argument("--model-version", required=True)
    edges.add_argument("--persist", action="store_true")

    paper = sub.add_parser(
        "paper",
        help="run chronological paper simulation (no live orders)",
    )
    paper.add_argument("--model-version", required=True)
    paper.add_argument("--persist", action="store_true")
    paper.add_argument(
        "--report",
        action="store_true",
        help="include full paper report payload",
    )
    return parser


def main(argv: list[str] | None = None, *, client: Any = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if client is None:
            from supabase import create_client

            settings = load_settings()
            client = create_client(
                settings.supabase_url,
                settings.supabase_secret_key.get_secret_value(),
            )
        else:
            settings = _settings_or_defaults()
        result = _dispatch(args, settings, client)
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(f"signals {args.command} failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


def _settings_or_defaults() -> Settings:
    """Tests inject a client without .env; build Settings-like defaults."""
    try:
        return load_settings()
    except Exception:
        return Settings(
            supabase_url="https://example.supabase.co",
            supabase_secret_key="test-secret",
            kalshi_api_key="test-key",
            kalshi_private_key="test-private",
        )


def _dispatch(args: argparse.Namespace, settings: Settings, client: Any) -> dict[str, Any]:
    markets = MarketRepository(client)
    signals = SignalRepository(client)
    if args.command == "edges":
        return _run_edges(args, settings, markets, signals)
    if args.command == "paper":
        return _run_paper(args, settings, markets, signals)
    raise ValueError(f"unknown command {args.command}")


def _run_edges(
    args: argparse.Namespace,
    settings: Settings,
    markets: MarketRepository,
    signals: SignalRepository,
) -> dict[str, Any]:
    mappings = markets.load_mapped_1x2_mappings()
    prediction_rows = signals.load_predictions(model_version=args.model_version)
    predictions = [_prediction_from_row(row) for row in prediction_rows]
    if not predictions:
        return {
            "status": "empty",
            "reason": "no predictions for model_version",
            "model_version": args.model_version,
            "edge_observations": 0,
        }

    policy = UncertaintyPolicy(margin=settings.signal_uncertainty_margin)
    # Group by fold for leakage-safe uncertainty; fold_index None → policy margin.
    by_fold: dict[int | None, list[Prediction]] = defaultdict(list)
    for pred in predictions:
        by_fold[pred.fold_index].append(pred)

    all_edges = []
    for prediction in predictions:
        earlier_tuples: list[tuple[tuple[float, float, float], int]] = []
        if prediction.fold_index is not None:
            for other in predictions:
                if (
                    other.fold_index is not None
                    and other.fold_index < prediction.fold_index
                    and other.kickoff_at < prediction.kickoff_at
                ):
                    # Without stored outcomes, fall back to configured margin.
                    pass
        enriched = attach_prediction_uncertainty(
            prediction, policy=policy, earlier=earlier_tuples
        )
        uncertainty = (
            enriched.uncertainty_for(
                next(
                    (
                        m.contract_outcome
                        for m in mappings
                        if m.match_id == prediction.match_id and m.contract_outcome
                    ),
                    "home",
                )
            )
            or settings.signal_uncertainty_margin
        )
        match_mappings = [m for m in mappings if m.match_id == prediction.match_id]
        for mapping in match_mappings:
            snaps = markets.load_snapshots_for_ticker(mapping.market_ticker)
            all_edges.extend(
                edges_for_snapshots(
                    prediction=enriched,
                    mapping=mapping,
                    snapshots=snaps,
                    uncertainty=float(uncertainty),
                )
            )

    if args.persist and all_edges:
        signals.append_edges(all_edges)

    metrics = model_vs_market_metrics(all_edges)
    return {
        "status": "ok",
        "model_version": args.model_version,
        "persisted": bool(args.persist),
        "live_orders": False,
        **metrics,
    }


def _run_paper(
    args: argparse.Namespace,
    settings: Settings,
    markets: MarketRepository,
    signals: SignalRepository,
) -> dict[str, Any]:
    mappings = markets.load_mapped_1x2_mappings()
    prediction_rows = signals.load_predictions(model_version=args.model_version)
    predictions = [_prediction_from_row(row) for row in prediction_rows]
    match_rows = markets.load_matches()
    matches_by_id = {
        row.id: MatchRecord(
            id=row.id,
            season=row.kickoff_at.year,
            kickoff_at=row.kickoff_at,
            home_team_id=row.home_team_id,
            away_team_id=row.away_team_id,
            status=row.status,
            home_score=None,
            away_score=None,
        )
        for row in match_rows
    }
    # Prefer finished scores from a fuller match load when available.
    try:
        from backtest.repository import BacktestRepository

        for finished in BacktestRepository(markets._client).load_finished_matches():
            matches_by_id[finished.id] = finished
    except Exception:
        pass

    snapshots_by_ticker: dict[str, list] = defaultdict(list)
    for mapping in mappings:
        snapshots_by_ticker[mapping.market_ticker] = markets.load_snapshots_for_ticker(
            mapping.market_ticker
        )

    config = PaperConfig.from_settings(settings)
    result = PaperSimulator(config).run(
        predictions=predictions,
        mappings=mappings,
        snapshots_by_ticker=dict(snapshots_by_ticker),
        matches_by_id=matches_by_id,
    )
    if args.persist:
        signals.append_paper_result(result.positions, result.fills)

    report = build_paper_report(result)
    payload: dict[str, Any] = {
        "status": "ok",
        "model_version": args.model_version,
        "persisted": bool(args.persist),
        "live_orders": False,
        "forbidden_order_endpoints": list(_FORBIDDEN_ORDER_HINTS),
        "entry_signals_fired": result.entry_signals_fired,
        "fills_accepted": result.fills_accepted,
        "fills_rejected": result.fills_rejected,
        "positions": len(result.positions),
        "net_pnl": report.net_pnl,
        "roi": report.roi,
        "exit_vs_hold_pnl_delta": report.exit_vs_hold_pnl_delta,
        "notes": report.notes,
        "owner_blockers": [
            "meaningful live/paper evaluation window undefined in SPEC.md",
            "trade size / fill assumptions use conservative settings defaults",
            "objective go/no-go thresholds undefined in SPEC.md",
        ],
    }
    if args.report:
        payload["report"] = report.to_payload()
    return payload


def _prediction_from_row(row: dict[str, Any]) -> Prediction:
    return Prediction(
        match_id=str(row["match_id"]),
        model_version=str(row["model_version"]),
        predicted_at=_parse_dt(row["predicted_at"]),
        kickoff_at=_parse_dt(row["kickoff_at"]),
        p_home=float(row["p_home"]),
        p_draw=float(row["p_draw"]),
        p_away=float(row["p_away"]),
        uncertainty_home=_optional_float(row.get("uncertainty_home")),
        uncertainty_draw=_optional_float(row.get("uncertainty_draw")),
        uncertainty_away=_optional_float(row.get("uncertainty_away")),
        fold_key=row.get("fold_key"),
        fold_index=int(row["fold_index"]) if row.get("fold_index") is not None else None,
        feature_set_version=row.get("feature_set_version"),
        source_run_key=row.get("source_run_key"),
        id=str(row["id"]) if row.get("id") else None,
    )


def _parse_dt(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _optional_float(value: object) -> float | None:
    return None if value is None else float(value)


if __name__ == "__main__":
    raise SystemExit(main())
