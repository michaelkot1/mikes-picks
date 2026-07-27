"""Signals CLI: predict, board, edges, paper, execute (dry-run by default)."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from backtest.repository import BacktestRepository
from features.builder import MatchRecord
from markets.models import MarketMatchMapping
from markets.repository import MarketRepository
from signals.edge import (
    EdgeComputationError,
    compute_board_edge,
    edges_for_snapshots,
    latest_prekickoff_snapshot,
    model_vs_market_metrics,
)
from signals.entry import EntryPolicy
from signals.execute import OrderRequest, order_request_from_entry_signal, submit_orders
from signals.models import Prediction
from signals.paper import PaperConfig, PaperSimulator
from signals.predict import fit_and_score, fit_and_score_walk_forward
from signals.report import (
    BoardRow,
    build_paper_report,
    format_board_table,
    write_board_csv,
)
from signals.repository import SignalRepository
from signals.uncertainty import UncertaintyPolicy, attach_prediction_uncertainty
from settings import Settings, load_settings

# Declared absent on board/paper/predict default paths (execute may POST only
# when Settings.live_orders is explicitly true).
_FORBIDDEN_ORDER_HINTS = (
    "create_order",
    "place_order",
    "cancel_order",
    "/portfolio/orders",
    "/portfolio/events/orders",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m signals",
        description=(
            "Predict export, MLS decision board, edge computation, paper "
            "trading, and gated execute (dry-run unless live_orders=true)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    predict = sub.add_parser(
        "predict",
        help="fit on finished history; score upcoming; upsert predictions",
    )
    predict.add_argument(
        "--model",
        choices=("poisson", "elo"),
        default="poisson",
        help="base 1X2 model (default: poisson)",
    )
    predict.add_argument(
        "--model-version",
        default=None,
        help="override stored model_version label",
    )
    predict.add_argument(
        "--no-calibrate",
        action="store_true",
        help="skip chronological holdout isotonic calibration",
    )
    predict.add_argument(
        "--persist",
        action="store_true",
        help="upsert scored predictions into Supabase",
    )
    predict.add_argument(
        "--targets",
        choices=("upcoming", "archive"),
        default="upcoming",
        help=(
            "upcoming unfinished fixtures (default), or walk-forward "
            "finished matches for settlement-aware paper (archive)"
        ),
    )
    predict.add_argument(
        "--mapped-only",
        action="store_true",
        help=(
            "with --targets archive, export only match_ids that have mapped "
            "KXMLSGAME 1X2 markets (default for archive when mappings exist)"
        ),
    )

    board = sub.add_parser(
        "board",
        help="per-match BUY/PASS decision board (no live orders)",
    )
    board.add_argument("--model-version", required=True)
    board.add_argument(
        "--csv",
        default=None,
        help="optional CSV path under data/ (gitignored)",
    )
    board.add_argument(
        "--no-table",
        action="store_true",
        help="suppress human-readable board table on stderr (JSON still on stdout)",
    )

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

    research_entry = sub.add_parser(
        "research-entry",
        help="M7-R1 entry-timing sweep on archive paper path (no live orders)",
    )
    research_entry.add_argument("--model-version", required=True)

    research_exit = sub.add_parser(
        "research-exit",
        help="M7-R4 exit vs hold sweep on archive paper path (no live orders)",
    )
    research_exit.add_argument("--model-version", required=True)

    execute = sub.add_parser(
        "execute",
        help=(
            "map BUY EntryPolicy signals → Kalshi order requests "
            "(dry-run unless live_orders=true)"
        ),
    )
    execute.add_argument("--model-version", required=True)
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client: Any = None,
    settings: Settings | None = None,
    kalshi_client: Any = None,
) -> int:
    args = build_parser().parse_args(argv)
    try:
        if client is None:
            from supabase import create_client

            settings = settings or load_settings()
            client = create_client(
                settings.supabase_url,
                settings.supabase_secret_key.get_secret_value(),
            )
        else:
            settings = settings or _settings_or_defaults()
        result = _dispatch(args, settings, client, kalshi_client=kalshi_client)
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(f"signals {args.command} failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    # Board table (human) defaults to stderr; JSON summary always on stdout.
    if (
        args.command == "board"
        and not getattr(args, "no_table", False)
        and "table" in result
    ):
        print(result.pop("table"), file=sys.stderr)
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


def _dispatch(
    args: argparse.Namespace,
    settings: Settings,
    client: Any,
    *,
    kalshi_client: Any = None,
) -> dict[str, Any]:
    markets = MarketRepository(client)
    signals = SignalRepository(client)
    if args.command == "predict":
        return _run_predict(args, settings, client, signals)
    if args.command == "board":
        return _run_board(args, settings, markets, signals)
    if args.command == "edges":
        return _run_edges(args, settings, markets, signals)
    if args.command == "paper":
        return _run_paper(args, settings, markets, signals)
    if args.command == "research-entry":
        return _run_research_entry(args, settings, markets, signals)
    if args.command == "research-exit":
        return _run_research_exit(args, settings, markets, signals)
    if args.command == "execute":
        return _run_execute(
            args, settings, markets, signals, kalshi_client=kalshi_client
        )
    raise ValueError(f"unknown command {args.command}")


def _run_predict(
    args: argparse.Namespace,
    settings: Settings,
    client: Any,
    signals: SignalRepository,
) -> dict[str, Any]:
    matches = BacktestRepository(client).load_all_matches()
    targets = getattr(args, "targets", "upcoming")
    if targets == "archive":
        target_ids = _archive_target_match_ids(
            client, mapped_only=bool(getattr(args, "mapped_only", False))
        )
        result = fit_and_score_walk_forward(
            matches,
            model_name=args.model,
            target_match_ids=target_ids,
            uncertainty_margin=settings.signal_uncertainty_margin,
            calibrate=not args.no_calibrate,
            model_version=args.model_version,
            source_run_key=f"signals-archive-{args.model}",
        )
    else:
        result = fit_and_score(
            matches,
            model_name=args.model,
            uncertainty_margin=settings.signal_uncertainty_margin,
            calibrate=not args.no_calibrate,
            model_version=args.model_version,
            source_run_key=f"signals-predict-{args.model}",
        )
    persisted = 0
    if args.persist and result.predictions:
        persisted = signals.upsert_predictions(result.predictions)
    return {
        "status": "ok",
        "command": "predict",
        "targets": result.targets,
        "model": result.model_name,
        "model_version": result.model_version,
        "calibrated": result.calibrated,
        "finished_train": result.finished_train,
        "upcoming_scored": result.upcoming_scored,
        "archive_scored": result.archive_scored,
        "fold_scheme": result.fold_scheme,
        "skipped_no_prob": result.skipped_no_prob,
        "persisted": persisted if args.persist else 0,
        "persist_requested": bool(args.persist),
        "live_orders": False,
    }


def _archive_target_match_ids(
    client: Any, *, mapped_only: bool
) -> set[str] | None:
    """Resolve which finished match ids to export for archive paper.

    Smallest default: when mapped KXMLSGAME 1X2 rows exist, filter to those
    match ids (paper only needs mapped markets). ``--mapped-only`` forces
    that filter even if empty (export nothing). Without mappings and without
    ``--mapped-only``, export all walk-forward eval rows.
    """
    markets = MarketRepository(client)
    mapped_ids = {
        mapping.match_id
        for mapping in markets.load_mapped_1x2_mappings()
        if mapping.match_id and mapping.series_ticker == "KXMLSGAME"
    }
    if mapped_only:
        return mapped_ids
    if mapped_ids:
        return mapped_ids
    return None


def _run_board(
    args: argparse.Namespace,
    settings: Settings,
    markets: MarketRepository,
    signals: SignalRepository,
) -> dict[str, Any]:
    prediction_rows = signals.load_predictions(model_version=args.model_version)
    predictions = [_prediction_from_row(row) for row in prediction_rows]
    if not predictions:
        return {
            "status": "empty",
            "reason": "no predictions for model_version",
            "model_version": args.model_version,
            "rows": 0,
            "buy_count": 0,
            "pass_count": 0,
            "live_orders": False,
        }

    match_meta = _match_display_meta(markets)
    mappings = markets.load_mapped_1x2_mappings()
    prop_mappings = markets.load_mapped_prop_mappings()
    mappings_by_match: dict[str, list[MarketMatchMapping]] = defaultdict(list)
    for mapping in mappings:
        if mapping.match_id:
            mappings_by_match[mapping.match_id].append(mapping)
    props_by_match: dict[str, list[MarketMatchMapping]] = defaultdict(list)
    for mapping in prop_mappings:
        if mapping.match_id:
            props_by_match[mapping.match_id].append(mapping)

    policy = EntryPolicy.from_settings(settings)
    poisson = _fit_poisson_for_props(markets)
    board_rows: list[BoardRow] = []
    for prediction in sorted(predictions, key=lambda p: (p.kickoff_at, p.match_id)):
        meta = match_meta.get(prediction.match_id, {})
        home = str(meta.get("home_team") or prediction.match_id[:8])
        away = str(meta.get("away_team") or "?")
        kickoff = prediction.kickoff_at.isoformat()
        match_mappings = mappings_by_match.get(prediction.match_id, [])
        if not match_mappings:
            board_rows.append(
                BoardRow(
                    match_id=prediction.match_id,
                    home_team=home,
                    away_team=away,
                    kickoff_at=kickoff,
                    contract_outcome="—",
                    market_ticker="",
                    p_home=prediction.p_home,
                    p_draw=prediction.p_draw,
                    p_away=prediction.p_away,
                    model_probability=None,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason="no_mapped_1x2_market",
                )
            )
        else:
            for mapping in sorted(
                match_mappings, key=lambda m: m.contract_outcome or ""
            ):
                board_rows.append(
                    _board_row_1x2(
                        prediction=prediction,
                        mapping=mapping,
                        markets=markets,
                        settings=settings,
                        policy=policy,
                        home=home,
                        away=away,
                        kickoff=kickoff,
                    )
                )

        # M7-R2: BTTS + main total (or explicit unmapped/unavailable).
        board_rows.extend(
            _board_rows_props(
                prediction=prediction,
                prop_mappings=props_by_match.get(prediction.match_id, []),
                markets=markets,
                settings=settings,
                policy=policy,
                poisson=poisson,
                home=home,
                away=away,
                kickoff=kickoff,
            )
        )

    buy_count = sum(1 for row in board_rows if row.decision == "BUY")
    csv_path = None
    if args.csv:
        csv_path = write_board_csv(board_rows, args.csv)

    from markets.props import summarize_prop_mapping_coverage

    # Coverage over all persisted mappings (includes unmapped BTTS/TOTAL).
    all_mapping_rows = [
        MarketMatchMapping(
            market_ticker=str(row["market_ticker"]),
            mapping_status=row.get("mapping_status") or "unmapped",  # type: ignore[arg-type]
            series_ticker=row.get("series_ticker"),
            match_id=str(row["match_id"]) if row.get("match_id") else None,
            contract_type=row.get("contract_type"),
            contract_outcome=row.get("contract_outcome"),
            mapping_note=row.get("mapping_note"),
        )
        for row in markets.load_mappings()
        if row.get("mapping_status") in {"mapped", "unmapped", "ambiguous"}
    ]

    payload: dict[str, Any] = {
        "status": "ok",
        "command": "board",
        "model_version": args.model_version,
        "rows": len(board_rows),
        "buy_count": buy_count,
        "pass_count": len(board_rows) - buy_count,
        "entry_policy": policy.to_payload(),
        "live_orders": False,
        "note": "BUY is an EntryPolicy indicator only — not a trade command.",
        "prop_coverage": summarize_prop_mapping_coverage(all_mapping_rows),
        "board": [row.to_dict() for row in board_rows],
    }
    if csv_path is not None:
        payload["csv"] = csv_path
    if not args.no_table:
        payload["table"] = format_board_table(board_rows)
    return payload


def _match_display_meta(markets: MarketRepository) -> dict[str, dict[str, str]]:
    """Resolve human team names via aliases for board display."""
    aliases = markets.load_team_aliases()
    name_by_team: dict[str, str] = {}
    for alias in aliases:
        # Prefer shorter alias names for compact table cells.
        current = name_by_team.get(alias.team_id)
        if current is None or len(alias.name) < len(current):
            name_by_team[alias.team_id] = alias.name

    meta: dict[str, dict[str, str]] = {}
    for row in markets.load_matches():
        meta[row.id] = {
            "home_team": name_by_team.get(row.home_team_id, row.home_team_id[:8]),
            "away_team": name_by_team.get(row.away_team_id, row.away_team_id[:8]),
            "status": row.status,
        }
    return meta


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
    ctx = _load_paper_context(args.model_version, markets, signals)
    config = PaperConfig.from_settings(settings)
    result = PaperSimulator(config).run(
        predictions=ctx["predictions"],
        mappings=ctx["mappings"],
        snapshots_by_ticker=ctx["snapshots_by_ticker"],
        matches_by_id=ctx["matches_by_id"],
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
        "timing": config.timing.to_payload(),
        "owner_blockers": [
            "meaningful live/paper evaluation window undefined in SPEC.md",
            "trade size / fill assumptions use conservative settings defaults",
            "objective go/no-go thresholds undefined in SPEC.md",
        ],
    }
    if args.report:
        payload["report"] = report.to_payload()
    return payload


def _run_research_entry(
    args: argparse.Namespace,
    settings: Settings,
    markets: MarketRepository,
    signals: SignalRepository,
) -> dict[str, Any]:
    from signals.research import recommend_entry_window, sweep_entry_timing

    ctx = _load_paper_context(args.model_version, markets, signals)
    rows = sweep_entry_timing(
        predictions=ctx["predictions"],
        mappings=ctx["mappings"],
        snapshots_by_ticker=ctx["snapshots_by_ticker"],
        matches_by_id=ctx["matches_by_id"],
        entry=EntryPolicy.from_settings(settings),
        exit_policy=PaperConfig.from_settings(settings).exit,
        contracts_per_trade=settings.paper_contracts_per_trade,
        min_ask_depth=settings.paper_min_ask_depth,
    )
    return {
        "status": "ok",
        "command": "research-entry",
        "model_version": args.model_version,
        "live_orders": False,
        "sweep": [row.to_payload() for row in rows],
        "recommendation": recommend_entry_window(rows),
        "note": "M7-R1 research only — see docs/m7_r1_entry_timing.md",
    }


def _run_research_exit(
    args: argparse.Namespace,
    settings: Settings,
    markets: MarketRepository,
    signals: SignalRepository,
) -> dict[str, Any]:
    from signals.research import sweep_exit_policy
    from signals.timing import EntryTimingPolicy

    ctx = _load_paper_context(args.model_version, markets, signals)
    timing = EntryTimingPolicy.from_settings(settings)
    rows = sweep_exit_policy(
        predictions=ctx["predictions"],
        mappings=ctx["mappings"],
        snapshots_by_ticker=ctx["snapshots_by_ticker"],
        matches_by_id=ctx["matches_by_id"],
        entry=EntryPolicy.from_settings(settings),
        timing=timing,
        uncertainty_margin=settings.signal_uncertainty_margin,
        contracts_per_trade=settings.paper_contracts_per_trade,
        min_ask_depth=settings.paper_min_ask_depth,
    )
    return {
        "status": "ok",
        "command": "research-exit",
        "model_version": args.model_version,
        "live_orders": False,
        "sweep": [row.to_payload() for row in rows],
        "note": "M7-R4 research only — see docs/m7_r4_exit_policy.md",
    }


def _load_paper_context(
    model_version: str,
    markets: MarketRepository,
    signals: SignalRepository,
) -> dict[str, Any]:
    mappings = markets.load_mapped_1x2_mappings()
    prediction_rows = signals.load_predictions(model_version=model_version)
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
    try:
        for finished in BacktestRepository(markets._client).load_finished_matches():
            matches_by_id[finished.id] = finished
    except Exception:
        pass

    snapshots_by_ticker: dict[str, list] = defaultdict(list)
    for mapping in mappings:
        snapshots_by_ticker[mapping.market_ticker] = markets.load_snapshots_for_ticker(
            mapping.market_ticker
        )
    return {
        "mappings": mappings,
        "predictions": predictions,
        "matches_by_id": matches_by_id,
        "snapshots_by_ticker": dict(snapshots_by_ticker),
    }


def _board_row_1x2(
    *,
    prediction: Prediction,
    mapping: MarketMatchMapping,
    markets: MarketRepository,
    settings: Settings,
    policy: EntryPolicy,
    home: str,
    away: str,
    kickoff: str,
) -> BoardRow:
    snaps = markets.load_snapshots_for_ticker(mapping.market_ticker)
    snapshot = latest_prekickoff_snapshot(snaps, kickoff_at=prediction.kickoff_at)
    uncertainty = (
        prediction.uncertainty_for(mapping.contract_outcome)  # type: ignore[arg-type]
        if mapping.contract_outcome
        else None
    ) or settings.signal_uncertainty_margin
    if snapshot is None:
        return BoardRow(
            match_id=prediction.match_id,
            home_team=home,
            away_team=away,
            kickoff_at=kickoff,
            contract_outcome=mapping.contract_outcome or "—",
            market_ticker=mapping.market_ticker,
            p_home=prediction.p_home,
            p_draw=prediction.p_draw,
            p_away=prediction.p_away,
            model_probability=(
                prediction.probability_for(mapping.contract_outcome)
                if mapping.contract_outcome
                else None
            ),
            break_even=None,
            edge=None,
            conservative_edge=None,
            decision="PASS",
            reason="no_prekickoff_quote",
        )
    try:
        edge = compute_board_edge(
            prediction=prediction,
            mapping=mapping,
            snapshot=snapshot,
            uncertainty=float(uncertainty),
        )
    except EdgeComputationError as exc:
        return BoardRow(
            match_id=prediction.match_id,
            home_team=home,
            away_team=away,
            kickoff_at=kickoff,
            contract_outcome=mapping.contract_outcome or "—",
            market_ticker=mapping.market_ticker,
            p_home=prediction.p_home,
            p_draw=prediction.p_draw,
            p_away=prediction.p_away,
            model_probability=None,
            break_even=None,
            edge=None,
            conservative_edge=None,
            decision="PASS",
            reason=f"edge_error:{type(exc).__name__}",
        )
    signal = policy.evaluate(edge)
    return BoardRow(
        match_id=prediction.match_id,
        home_team=home,
        away_team=away,
        kickoff_at=kickoff,
        contract_outcome=edge.contract_outcome,
        market_ticker=edge.market_ticker,
        p_home=prediction.p_home,
        p_draw=prediction.p_draw,
        p_away=prediction.p_away,
        model_probability=edge.model_probability,
        break_even=float(edge.break_even_probability),
        edge=edge.edge,
        conservative_edge=edge.conservative_edge,
        decision="BUY" if signal.should_enter else "PASS",
        reason=signal.reason,
    )


def _board_rows_props(
    *,
    prediction: Prediction,
    prop_mappings: list[MarketMatchMapping],
    markets: MarketRepository,
    settings: Settings,
    policy: EntryPolicy,
    poisson: Any,
    home: str,
    away: str,
    kickoff: str,
) -> list[BoardRow]:
    from markets.props import prop_from_mapping
    from signals.props_edge import compute_prop_edge, evaluate_prop_entry

    rows: list[BoardRow] = []
    present_labels = {
        (prop_from_mapping(m).label if prop_from_mapping(m) else "")
        for m in prop_mappings
    }
    for required, reason in (
        ("btts", "unmapped_btts"),
        ("over_2.5", "unmapped_main_total"),
    ):
        if required not in present_labels:
            rows.append(
                BoardRow(
                    match_id=prediction.match_id,
                    home_team=home,
                    away_team=away,
                    kickoff_at=kickoff,
                    contract_outcome=required,
                    market_ticker="",
                    p_home=prediction.p_home,
                    p_draw=prediction.p_draw,
                    p_away=prediction.p_away,
                    model_probability=None,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason=reason,
                )
            )

    if poisson is None:
        for mapping in prop_mappings:
            prop = prop_from_mapping(mapping)
            rows.append(
                BoardRow(
                    match_id=prediction.match_id,
                    home_team=home,
                    away_team=away,
                    kickoff_at=kickoff,
                    contract_outcome=prop.label if prop else "prop",
                    market_ticker=mapping.market_ticker,
                    p_home=prediction.p_home,
                    p_draw=prediction.p_draw,
                    p_away=prediction.p_away,
                    model_probability=None,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason="prop_model_unavailable",
                )
            )
        return rows

    match_row = _match_record_for_id(markets, prediction.match_id)
    if match_row is None:
        for mapping in prop_mappings:
            prop = prop_from_mapping(mapping)
            rows.append(
                BoardRow(
                    match_id=prediction.match_id,
                    home_team=home,
                    away_team=away,
                    kickoff_at=kickoff,
                    contract_outcome=prop.label if prop else "prop",
                    market_ticker=mapping.market_ticker,
                    p_home=prediction.p_home,
                    p_draw=prediction.p_draw,
                    p_away=prediction.p_away,
                    model_probability=None,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason="prop_match_unavailable",
                )
            )
        return rows

    for mapping in sorted(prop_mappings, key=lambda m: m.market_ticker):
        prop = prop_from_mapping(mapping)
        label = prop.label if prop else "prop"
        snaps = markets.load_snapshots_for_ticker(mapping.market_ticker)
        snapshot = latest_prekickoff_snapshot(
            snaps, kickoff_at=prediction.kickoff_at
        )
        if snapshot is None:
            rows.append(
                BoardRow(
                    match_id=prediction.match_id,
                    home_team=home,
                    away_team=away,
                    kickoff_at=kickoff,
                    contract_outcome=label,
                    market_ticker=mapping.market_ticker,
                    p_home=prediction.p_home,
                    p_draw=prediction.p_draw,
                    p_away=prediction.p_away,
                    model_probability=None,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason="no_prekickoff_quote",
                )
            )
            continue
        try:
            edge = compute_prop_edge(
                model=poisson,
                match=match_row,
                mapping=mapping,
                snapshot=snapshot,
                uncertainty=settings.signal_uncertainty_margin,
            )
        except EdgeComputationError as exc:
            rows.append(
                BoardRow(
                    match_id=prediction.match_id,
                    home_team=home,
                    away_team=away,
                    kickoff_at=kickoff,
                    contract_outcome=label,
                    market_ticker=mapping.market_ticker,
                    p_home=prediction.p_home,
                    p_draw=prediction.p_draw,
                    p_away=prediction.p_away,
                    model_probability=None,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason=f"prop_edge_error:{type(exc).__name__}",
                )
            )
            continue
        signal = evaluate_prop_entry(edge, policy)
        rows.append(
            BoardRow(
                match_id=prediction.match_id,
                home_team=home,
                away_team=away,
                kickoff_at=kickoff,
                contract_outcome=edge.prop_label,
                market_ticker=edge.market_ticker,
                p_home=prediction.p_home,
                p_draw=prediction.p_draw,
                p_away=prediction.p_away,
                model_probability=edge.model_probability,
                break_even=float(edge.break_even_probability),
                edge=edge.edge,
                conservative_edge=edge.conservative_edge,
                decision="BUY" if signal.should_enter else "PASS",
                reason=signal.reason,
            )
        )
    return rows


def _fit_poisson_for_props(markets: MarketRepository) -> Any:
    try:
        from models.poisson import PoissonModel

        finished = BacktestRepository(markets._client).load_finished_matches()
        if len(finished) < 30:
            return None
        model = PoissonModel()
        model.fit(finished)
        return model
    except Exception:
        return None


def _match_record_for_id(
    markets: MarketRepository, match_id: str
) -> MatchRecord | None:
    for row in markets.load_matches():
        if row.id != match_id:
            continue
        return MatchRecord(
            id=row.id,
            season=row.kickoff_at.year,
            kickoff_at=row.kickoff_at,
            home_team_id=row.home_team_id,
            away_team_id=row.away_team_id,
            status=row.status,
            home_score=None,
            away_score=None,
        )
    return None


def _run_execute(
    args: argparse.Namespace,
    settings: Settings,
    markets: MarketRepository,
    signals: SignalRepository,
    *,
    kalshi_client: Any = None,
) -> dict[str, Any]:
    """BUY signals → order requests; POST only when live_orders=true."""
    prediction_rows = signals.load_predictions(model_version=args.model_version)
    predictions = [_prediction_from_row(row) for row in prediction_rows]
    if not predictions:
        return {
            "status": "empty",
            "command": "execute",
            "reason": "no predictions for model_version",
            "model_version": args.model_version,
            "live_orders": bool(settings.live_orders),
            "mode": "dry_run" if not settings.live_orders else "live",
            "orders": [],
            "submitted": 0,
        }

    mappings = markets.load_mapped_1x2_mappings()
    mappings_by_match: dict[str, list[MarketMatchMapping]] = defaultdict(list)
    for mapping in mappings:
        if mapping.match_id:
            mappings_by_match[mapping.match_id].append(mapping)

    policy = EntryPolicy.from_settings(settings)
    count = int(settings.risk_max_contracts)
    order_requests: list[OrderRequest] = []
    for prediction in sorted(predictions, key=lambda p: (p.kickoff_at, p.match_id)):
        for mapping in sorted(
            mappings_by_match.get(prediction.match_id, []),
            key=lambda m: m.contract_outcome or "",
        ):
            snaps = markets.load_snapshots_for_ticker(mapping.market_ticker)
            snapshot = latest_prekickoff_snapshot(
                snaps, kickoff_at=prediction.kickoff_at
            )
            if snapshot is None:
                continue
            uncertainty = (
                prediction.uncertainty_for(mapping.contract_outcome)  # type: ignore[arg-type]
                if mapping.contract_outcome
                else None
            ) or settings.signal_uncertainty_margin
            try:
                edge = compute_board_edge(
                    prediction=prediction,
                    mapping=mapping,
                    snapshot=snapshot,
                    uncertainty=float(uncertainty),
                )
            except EdgeComputationError:
                continue
            signal = policy.evaluate(edge)
            request = order_request_from_entry_signal(signal, count=count)
            if request is not None:
                order_requests.append(request)

    if settings.live_orders and kalshi_client is None:
        from markets.kalshi import KalshiClient

        kalshi_client = KalshiClient(
            api_key_id=settings.kalshi_api_key.get_secret_value(),
            private_key_pem=settings.kalshi_private_key.get_secret_value(),
            base_url=settings.kalshi_api_base_url,
        )

    result = submit_orders(
        order_requests,
        settings=settings,
        kalshi_client=kalshi_client,
    )
    return {
        "command": "execute",
        "model_version": args.model_version,
        "buy_signals": len(order_requests),
        "entry_policy": policy.to_payload(),
        "risk_max_contracts": count,
        **result,
    }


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
