"""Tennis signals CLI: board, edges, paper, report, review, set-score, execute.

Board (T6-2) fits the best calibrated model on finished history, scores
today's scheduled mapped matches, and renders a BUY/PASS decision table.
Ops edges / execute paths default to **exact UTC today** mapped
markets/matches (aligned with slate ingest). ``load_matches(today_only=True)``
still uses a today∪today+1 window for map/board discovery; execute applies
an additional exact-UTC-today filter. Pass ``--all-open`` only for deliberate
historical scoring. Paper replay may use a fixture window independent of
today-only. Review (T8-5) scores **all** persisted predictions vs finished
outcomes (not only accepted paper trades). Set-score (T9-F11) predicts a
best-of-3 scoreline distribution for a day's matches straight from
``tennis_matches`` — no Kalshi mapping required, no market comparison, and
no trade signal. Live POSTs require ``tennis_live_orders=true`` (default
false; independent of MLS ``live_orders``).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from markets.models import MarketSnapshot
from settings import Settings, load_settings
from tennis.features.builder import TennisMatchRecord
from tennis.markets.models import TennisMarketMatchMapping
from tennis.markets.repository import TennisMarketRepository
from tennis.signals.edge import (
    EdgeComputationError,
    compute_board_edge,
    compute_edge,
    edges_for_snapshots,
    latest_prekickoff_snapshot,
)
from tennis.signals.entry import EntryPolicy
from tennis.signals.execute import (
    order_request_from_entry_signal,
    submit_orders,
)
from tennis.signals.paper import PaperConfig, PaperSimulator
from tennis.signals.models import Prediction
from tennis.signals.predict import (
    DEFAULT_PAPER_MODEL_VERSION,
    prediction_from_record,
    prediction_from_row,
)
from tennis.signals.report import (
    TennisBoardRow,
    build_paper_report,
    empty_paper_report,
    format_board_table,
    write_board_csv,
)
from tennis.signals.repository import TennisSignalRepository

# Module-level default for non-execute payloads. Live gate is
# Settings.tennis_live_orders (default false) — never MLS live_orders.
LIVE_ORDERS_ENABLED = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tennis.signals",
        description=(
            "Tennis edge computation, paper trading, board, and gated execute "
            "(dry-run unless tennis_live_orders=true)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    board = sub.add_parser(
        "board",
        help="per-match BUY/PASS decision board (today-only, no live orders)",
    )
    board.add_argument(
        "--model-version",
        default=DEFAULT_PAPER_MODEL_VERSION,
        help=f"prediction model_version (default: {DEFAULT_PAPER_MODEL_VERSION})",
    )
    board.add_argument(
        "--persist",
        action="store_true",
        help="upsert fresh predictions into Supabase",
    )
    board.add_argument(
        "--csv",
        default=None,
        help="optional CSV path under data/boards/ (gitignored)",
    )
    board.add_argument(
        "--no-table",
        action="store_true",
        help="suppress human-readable board table on stderr (JSON still on stdout)",
    )
    board.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
    )
    board.add_argument(
        "--all-open",
        action="store_true",
        help=(
            "score all mapped scheduled matches (disable today-only "
            "UTC schedule window; demo / research only)"
        ),
    )

    edges = sub.add_parser(
        "edges",
        help="compute model-vs-market edges for today's mapped markets (default)",
    )
    edges.add_argument(
        "--model-version",
        default=DEFAULT_PAPER_MODEL_VERSION,
        help=f"prediction model_version (default: {DEFAULT_PAPER_MODEL_VERSION})",
    )
    edges.add_argument("--persist", action="store_true")
    edges.add_argument(
        "--all-open",
        action="store_true",
        help="score all mapped markets (disable today-only UTC filter)",
    )
    edges.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
    )

    paper = sub.add_parser(
        "paper",
        help="run chronological paper simulation (no live orders)",
    )
    paper.add_argument(
        "--model-version",
        default=DEFAULT_PAPER_MODEL_VERSION,
    )
    paper.add_argument("--persist", action="store_true")
    paper.add_argument(
        "--report",
        action="store_true",
        help="include full paper report payload",
    )
    paper.add_argument(
        "--all-open",
        action="store_true",
        help="include all mapped matches (default: today-only for live ops path)",
    )
    paper.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD",
    )

    report = sub.add_parser(
        "report",
        help="summarize paper ledger (empty ledger → zeroed report)",
    )
    report.add_argument(
        "--model-version",
        default=None,
        help="optional filter; empty ledger still returns a valid report",
    )

    review = sub.add_parser(
        "review",
        help=(
            "score ALL persisted predictions vs finished outcomes "
            "(Brier / log loss; vs market mid when available)"
        ),
    )
    review.add_argument(
        "--model-version",
        default=None,
        help="optional model_version filter",
    )
    review.add_argument(
        "--day",
        type=str,
        default=None,
        help="filter by kickoff UTC date YYYY-MM-DD",
    )
    review.add_argument(
        "--include-rows",
        action="store_true",
        help="include per-prediction scored rows in JSON output",
    )

    set_score = sub.add_parser(
        "set-score",
        help=(
            "best-of-3 set-score distribution for a day's matches "
            "(no market data, no orders — diagnostics only)"
        ),
    )
    set_score.add_argument(
        "--model-version",
        default=None,
        help="set-score model_version (default: tennis-setscore-elo-v1)",
    )
    set_score.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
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
        "--csv",
        default=None,
        help="optional CSV path under data/boards/ (gitignored)",
    )
    set_score.add_argument(
        "--json-out",
        default=None,
        help="optional JSON path under data/boards/ (gitignored)",
    )
    set_score.add_argument(
        "--include-skips",
        action="store_true",
        help="list every skipped match with its reason",
    )

    execute = sub.add_parser(
        "execute",
        help=(
            "map today's BUY EntryPolicy signals → Kalshi order requests "
            "(dry-run unless tennis_live_orders=true)"
        ),
    )
    execute.add_argument(
        "--model-version",
        default=DEFAULT_PAPER_MODEL_VERSION,
        help=f"prediction model_version (default: {DEFAULT_PAPER_MODEL_VERSION})",
    )
    execute.add_argument(
        "--all-open",
        action="store_true",
        help="include all mapped matches (default: exact UTC today only)",
    )
    execute.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
    )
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
        result = _dispatch(
            args, settings, client, kalshi_client=kalshi_client
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(
            f"tennis.signals {args.command} failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    if (
        args.command == "board"
        and not getattr(args, "no_table", False)
        and "table" in result
    ):
        print(result.pop("table"), file=sys.stderr)
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


def _settings_or_defaults() -> Settings:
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
    if args.command == "board":
        return _run_board(args, settings, client)
    if args.command == "edges":
        return _run_edges(args, settings, client)
    if args.command == "paper":
        return _run_paper(args, settings, client)
    if args.command == "report":
        return _run_report(args, client)
    if args.command == "review":
        return _run_review(args, client)
    if args.command == "set-score":
        return _run_set_score(args, client)
    if args.command == "execute":
        return _run_execute(
            args, settings, client, kalshi_client=kalshi_client
        )
    raise ValueError(f"unknown command {args.command}")


def _run_board(
    args: argparse.Namespace, settings: Settings, client: Any
) -> dict[str, Any]:
    """T6-1/T6-2 / T-M9: shared board assembly → BUY/PASS/WATCH table.

    Model fit uses finished matches only; predictions for today's mapped
    slate. ``--model-version`` resolves via ``tennis.models.registry``.
    """
    from tennis.models.registry import UnknownModelVersionError
    from tennis.signals.board_data import assemble_board

    today = _parse_today(args.today) if args.today else datetime.now(timezone.utc).date()
    today_only = not bool(getattr(args, "all_open", False))
    # When --today freezes the slate day, also freeze the policy clock to noon
    # UTC that day so historical fixtures stay pre_kickoff (T9-6).
    now = (
        datetime(today.year, today.month, today.day, 12, 0, tzinfo=timezone.utc)
        if args.today
        else None
    )
    try:
        result = assemble_board(
            client=client,
            settings=settings,
            model_version=str(args.model_version),
            today=today,
            today_only=today_only,
            persist=bool(args.persist),
            now=now,
        )
    except UnknownModelVersionError as exc:
        raise ValueError(str(exc)) from exc

    payload = result.to_payload()
    csv_path = None
    if args.csv:
        csv_path = write_board_csv(result.rows, args.csv)
        payload["csv"] = csv_path
    if not getattr(args, "no_table", False):
        payload["table"] = format_board_table(result.rows)
    return payload


def _board_row_tennis(
    *,
    prediction: Prediction,
    mapping: TennisMarketMatchMapping,
    market_repo: TennisMarketRepository,
    settings: Settings,
    policy: EntryPolicy,
    player_a: str,
    player_b: str,
    kickoff: str,
) -> TennisBoardRow:
    """Legacy helper retained for execute-path callers; prefer board_data."""
    from tennis.signals.board_data import _board_row_tennis as _shared_row
    from tennis.signals.live_edge_policy import MatchPhase

    row, _ = _shared_row(
        prediction=prediction,
        mapping=mapping,
        market_repo=market_repo,
        settings=settings,
        policy=policy,
        player_a=player_a,
        player_b=player_b,
        kickoff=kickoff,
        status="scheduled",
        set_scores=None,
        phase=MatchPhase.PRE_KICKOFF,
        now=datetime.now(timezone.utc),
    )
    return row


def _load_all_tennis_matches(client: Any) -> list[TennisMatchRecord]:
    """Load all tennis_matches rows as TennisMatchRecord for model fitting."""
    from tennis.signals.board_data import _load_all_tennis_matches as _shared_load

    return _shared_load(client)


def _player_display_names(client: Any) -> dict[str, str]:
    """Load player aliases; pick shortest name per player for compact board."""
    names: dict[str, str] = {}
    start = 0
    page = 1000
    while True:
        result = (
            client.table("tennis_player_aliases")
            .select("player_id,name")
            .range(start, start + page - 1)
            .execute()
        )
        batch = list(getattr(result, "data", None) or [])
        for row in batch:
            pid = str(row["player_id"])
            name = str(row["name"])
            current = names.get(pid)
            if current is None or len(name) < len(current):
                names[pid] = name
        if len(batch) < page:
            break
        start += page
    return names


def _parse_dt_safe(value: object) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return datetime(2026, 1, 1, tzinfo=timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _run_execute(
    args: argparse.Namespace,
    settings: Settings,
    client: Any,
    *,
    kalshi_client: Any = None,
) -> dict[str, Any]:
    """BUY signals on exact-UTC-today mapped matches → order requests.

    Default ``today_only`` is exact UTC calendar day (stricter than
    ``load_matches(today_only=True)`` which uses today∪today+1). Live POST
    only when ``settings.tennis_live_orders`` is True — never MLS
    ``live_orders``.
    """
    today_only = not bool(args.all_open)
    today = _parse_today(args.today) if args.today else datetime.now(timezone.utc).date()
    market_repo = TennisMarketRepository(client)
    signal_repo = TennisSignalRepository(client)

    predictions = [
        prediction_from_row(row)
        for row in signal_repo.load_predictions(model_version=args.model_version)
    ]
    tennis_live = bool(settings.tennis_live_orders)
    if not predictions:
        return {
            "status": "empty",
            "command": "execute",
            "reason": "no predictions for model_version",
            "model_version": args.model_version,
            "today": str(today),
            "today_only": today_only,
            "today_rule": "exact_utc_today" if today_only else "all_open",
            "tennis_live_orders": tennis_live,
            "live_orders": False,
            "mode": "dry_run" if not tennis_live else "live",
            "orders": [],
            "submitted": 0,
            "buy_signals": 0,
        }

    mappings = [
        _mapping_from_row(row)
        for row in market_repo.load_mappings()
        if row.get("mapping_status") == "mapped"
    ]
    if today_only:
        # Repository today_only = today∪today+1; execute keeps exact UTC today.
        window = market_repo.load_matches(today=today, today_only=True)
        match_ids = {
            m.id
            for m in window
            if m.scheduled_start_at.astimezone(timezone.utc).date() == today
        }
        mappings = [m for m in mappings if m.match_id in match_ids]
        predictions = [p for p in predictions if p.match_id in match_ids]

    policy = EntryPolicy.from_settings(settings)
    count = int(settings.risk_max_contracts)
    order_requests = []
    for prediction in sorted(predictions, key=lambda p: (p.kickoff_at, p.match_id)):
        match_mappings = [
            m for m in mappings if m.match_id == prediction.match_id
        ]
        for mapping in sorted(
            match_mappings, key=lambda m: m.contract_outcome or ""
        ):
            snaps = market_repo.load_snapshots_for_ticker(mapping.market_ticker)
            snapshot = latest_prekickoff_snapshot(
                snaps, kickoff_at=prediction.kickoff_at
            )
            if snapshot is None:
                continue
            uncertainty = float(settings.signal_uncertainty_margin)
            try:
                edge = compute_board_edge(
                    prediction=prediction,
                    mapping=mapping,
                    snapshot=snapshot,
                    uncertainty=uncertainty,
                )
            except EdgeComputationError:
                continue
            signal = policy.evaluate(edge)
            request = order_request_from_entry_signal(signal, count=count)
            if request is not None:
                order_requests.append(request)

    if tennis_live and kalshi_client is None:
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
        "today": str(today),
        "today_only": today_only,
        "today_rule": "exact_utc_today" if today_only else "all_open",
        "buy_signals": len(order_requests),
        "entry_policy": policy.to_payload(),
        "risk_max_contracts": count,
        "tennis_live_orders": tennis_live,
        "live_orders": False,
        **result,
    }


def _run_edges(
    args: argparse.Namespace, settings: Settings, client: Any
) -> dict[str, Any]:
    today_only = not bool(args.all_open)
    today = _parse_today(args.today) if args.today else datetime.now(timezone.utc).date()
    market_repo = TennisMarketRepository(client)
    signal_repo = TennisSignalRepository(client)

    predictions = [
        prediction_from_row(row)
        for row in signal_repo.load_predictions(model_version=args.model_version)
    ]
    pred_by_match = {p.match_id: p for p in predictions}

    mappings = [
        _mapping_from_row(row)
        for row in market_repo.load_mappings()
        if row.get("mapping_status") == "mapped"
    ]
    matches = market_repo.load_matches(today=today, today_only=today_only)
    match_ids = {m.id for m in matches}
    if today_only:
        mappings = [m for m in mappings if m.match_id in match_ids]

    uncertainty = float(settings.signal_uncertainty_margin)
    edges = []
    skipped = 0
    for mapping in mappings:
        if mapping.match_id is None:
            continue
        prediction = pred_by_match.get(mapping.match_id)
        if prediction is None:
            skipped += 1
            continue
        snaps = market_repo.load_snapshots_for_ticker(mapping.market_ticker)
        computed = edges_for_snapshots(
            prediction=prediction,
            mapping=mapping,
            snapshots=snaps,
            uncertainty=uncertainty,
        )
        if not computed and snaps:
            # Fall back to latest pre-start snapshot once.
            latest = max(snaps, key=lambda s: s.observed_at)
            try:
                computed = [
                    compute_edge(
                        prediction=prediction,
                        mapping=mapping,
                        snapshot=latest,
                        uncertainty=uncertainty,
                    )
                ]
            except EdgeComputationError:
                skipped += 1
                continue
        edges.extend(computed)

    if args.persist and edges:
        signal_repo.append_edges(edges)

    return {
        "command": "edges",
        "model_version": args.model_version,
        "today_only": today_only,
        "today": str(today),
        "edge_count": len(edges),
        "skipped": skipped,
        "persisted": bool(args.persist),
        "live_orders": LIVE_ORDERS_ENABLED,
        "tennis_live_orders": bool(settings.tennis_live_orders),
        "tables": ["tennis_edge_observations"] if args.persist else [],
    }


def _run_paper(
    args: argparse.Namespace, settings: Settings, client: Any
) -> dict[str, Any]:
    today_only = not bool(args.all_open)
    today = _parse_today(args.today) if args.today else datetime.now(timezone.utc).date()
    market_repo = TennisMarketRepository(client)
    signal_repo = TennisSignalRepository(client)

    predictions = [
        prediction_from_row(row)
        for row in signal_repo.load_predictions(model_version=args.model_version)
    ]
    mappings = [
        _mapping_from_row(row)
        for row in market_repo.load_mappings()
        if row.get("mapping_status") == "mapped"
    ]
    match_rows = market_repo.load_matches(today=today, today_only=today_only)
    matches_by_id = {
        m.id: TennisMatchRecord(
            id=m.id,
            season=m.scheduled_start_at.year,
            scheduled_start_at=m.scheduled_start_at,
            player_a_id=m.player_a_id,
            player_b_id=m.player_b_id,
            status=m.status,
        )
        for m in match_rows
    }
    # Enrich finished fields from tennis_matches if present in raw table.
    for raw in _load_match_details(client, list(matches_by_id)):
        mid = str(raw["id"])
        base = matches_by_id.get(mid)
        if base is None:
            continue
        matches_by_id[mid] = TennisMatchRecord(
            id=base.id,
            season=int(raw.get("season") or base.season),
            scheduled_start_at=base.scheduled_start_at,
            player_a_id=base.player_a_id,
            player_b_id=base.player_b_id,
            status=str(raw.get("status") or base.status),
            surface=raw.get("surface"),  # type: ignore[arg-type]
            winner_player_id=(
                str(raw["winner_player_id"]) if raw.get("winner_player_id") else None
            ),
            is_retirement=bool(raw.get("is_retirement") or False),
            is_walkover=bool(raw.get("is_walkover") or False),
        )

    if today_only:
        allowed = set(matches_by_id)
        mappings = [m for m in mappings if m.match_id in allowed]
        predictions = [p for p in predictions if p.match_id in allowed]

    snapshots_by_ticker: dict[str, list[MarketSnapshot]] = {}
    for mapping in mappings:
        snapshots_by_ticker[mapping.market_ticker] = (
            market_repo.load_snapshots_for_ticker(mapping.market_ticker)
        )

    config = PaperConfig.from_settings(settings)
    result = PaperSimulator(config).run(
        predictions=predictions,
        mappings=mappings,
        snapshots_by_ticker=snapshots_by_ticker,
        matches_by_id=matches_by_id,
    )
    if args.persist:
        signal_repo.append_paper_result(result.positions, result.fills)
        signal_repo.append_edges(result.edges)

    payload: dict[str, Any] = {
        "command": "paper",
        "model_version": args.model_version,
        "today_only": today_only,
        "today": str(today),
        "entry_signals_fired": result.entry_signals_fired,
        "positions": len(result.positions),
        "fills_accepted": result.fills_accepted,
        "fills_rejected": result.fills_rejected,
        "edges": len(result.edges),
        "persisted": bool(args.persist),
        "live_orders": LIVE_ORDERS_ENABLED,
        "tennis_live_orders": bool(settings.tennis_live_orders),
        "tables": (
            [
                "tennis_paper_trades",
                "tennis_paper_fills",
                "tennis_edge_observations",
            ]
            if args.persist
            else []
        ),
    }
    if args.report:
        payload["report"] = build_paper_report(result).to_payload()
    return payload


def _run_report(args: argparse.Namespace, client: Any) -> dict[str, Any]:
    signal_repo = TennisSignalRepository(client)
    rows = signal_repo.load_paper_trades()
    if args.model_version:
        rows = [r for r in rows if r.get("model_version") == args.model_version]
    if not rows:
        report = empty_paper_report()
        return {
            "command": "report",
            "empty": True,
            "live_orders": LIVE_ORDERS_ENABLED,
            "report": report.to_payload(),
        }

    # Reconstruct a minimal PaperSimulationResult from ledger rows for metrics.
    from tennis.signals.models import PositionState
    from tennis.signals.paper import PaperSimulationResult

    positions: list[PositionState] = []
    for row in rows:
        positions.append(
            PositionState(
                trade_key=str(row["trade_key"]),
                match_id=str(row["match_id"]),
                market_ticker=str(row["market_ticker"]),
                contract_outcome=row["contract_outcome"],  # type: ignore[arg-type]
                model_version=str(row["model_version"]),
                contracts=int(row["contracts"]),
                entry_observed_at=_parse_dt(row["entry_observed_at"]),
                entry_price=Decimal(str(row["entry_price"])),
                entry_fee=Decimal(str(row["entry_fee"])),
                entry_break_even=Decimal(str(row["entry_break_even"])),
                entry_model_probability=float(row["entry_model_probability"]),
                entry_conservative_edge=float(row["entry_conservative_edge"]),
                kickoff_at=_parse_dt(
                    row.get("exit_observed_at") or row["entry_observed_at"]
                ),
                status=str(row["status"]),  # type: ignore[arg-type]
                exit_reason=row.get("exit_reason"),  # type: ignore[arg-type]
                settlement_outcome=row.get("settlement_outcome"),  # type: ignore[arg-type]
                realized_pnl=(
                    Decimal(str(row["realized_pnl"]))
                    if row.get("realized_pnl") is not None
                    else None
                ),
                held_to_settlement_pnl=(
                    Decimal(str(row["held_to_settlement_pnl"]))
                    if row.get("held_to_settlement_pnl") is not None
                    else None
                ),
            )
        )
    result = PaperSimulationResult(positions=positions)
    return {
        "command": "report",
        "empty": False,
        "trade_rows": len(rows),
        "live_orders": LIVE_ORDERS_ENABLED,
        "report": build_paper_report(result).to_payload(),
    }


def _run_review(args: argparse.Namespace, client: Any) -> dict[str, Any]:
    """T8-5: score all persisted predictions vs finished outcomes (+ optional mid)."""
    from tennis.signals.review import (
        market_mids_from_snapshots,
        score_prediction_rows,
    )

    signal_repo = TennisSignalRepository(client)
    market_repo = TennisMarketRepository(client)
    day = _parse_today(args.day) if args.day else None

    prediction_rows = signal_repo.load_predictions(model_version=args.model_version)
    match_rows = _load_match_rows_for_review(client)

    kickoff_by_match = {
        str(row["match_id"]): _parse_dt(row["kickoff_at"])
        for row in prediction_rows
        if row.get("match_id") and row.get("kickoff_at")
    }
    mappings = market_repo.load_mappings()
    snapshots_by_ticker: dict[str, list[MarketSnapshot]] = {}
    for mapping in mappings:
        if mapping.get("mapping_status") != "mapped":
            continue
        if mapping.get("contract_outcome") != "player_a":
            continue
        ticker = str(mapping.get("market_ticker") or "")
        if not ticker or ticker in snapshots_by_ticker:
            continue
        snapshots_by_ticker[ticker] = market_repo.load_snapshots_for_ticker(ticker)

    mids = market_mids_from_snapshots(
        mappings=mappings,
        snapshots_by_ticker=snapshots_by_ticker,
        kickoff_by_match=kickoff_by_match,
    )
    scored, summary = score_prediction_rows(
        prediction_rows,
        match_rows,
        day=day,
        model_version=args.model_version,
        market_mid_by_match=mids,
    )
    payload: dict[str, Any] = {
        "command": "review",
        "live_orders": LIVE_ORDERS_ENABLED,
        "tennis_live_orders": False,
        "summary": summary.to_payload(),
    }
    if getattr(args, "include_rows", False):
        payload["rows"] = [row.to_dict() for row in scored]
    return payload


_SET_SCORE_COLUMNS = (
    "match_id",
    "kickoff_at",
    "status",
    "player_a",
    "player_b",
    "best_of",
    "p_match_a",
    "p_set_a",
    "p_2_0",
    "p_2_1",
    "p_1_2",
    "p_0_2",
    "most_likely_scoreline",
    "expected_sets",
    "expected_total_games",
)


def _run_set_score(args: argparse.Namespace, client: Any) -> dict[str, Any]:
    """T9-F11: score one day's matches with a best-of-3 set-score model.

    History is restricted to finished matches that started strictly before
    the target UTC day, so same-day results can never leak into the fit.
    """
    from tennis.models.registry import (
        default_set_score_version,
        fit_registered_set_score_model,
    )
    from tennis.signals.board_data import (
        _load_all_tennis_matches as _shared_load,
        _player_display_names as _shared_names,
    )

    version = str(args.model_version or default_set_score_version())
    day = (
        _parse_today(args.today)
        if args.today
        else datetime.now(timezone.utc).date()
    )
    day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    day_end = day_start + timedelta(days=1)

    all_matches, _ = _shared_load(client)
    history = [
        match
        for match in all_matches
        if match.is_finished
        and match.scheduled_start_at.astimezone(timezone.utc) < day_start
    ]
    targets = sorted(
        (
            match
            for match in all_matches
            if day_start
            <= match.scheduled_start_at.astimezone(timezone.utc)
            < day_end
        ),
        key=lambda match: (match.scheduled_start_at, match.id),
    )

    model = fit_registered_set_score_model(
        version,
        history,
        min_prior_matches=args.min_prior_matches,
        min_prior_sets=args.min_prior_sets,
    )
    names = _shared_names(client)

    rows: list[dict[str, Any]] = []
    skips: list[dict[str, Any]] = []
    skipped_by_reason: dict[str, int] = {}
    for match in targets:
        prediction = model.predict_set_score(match)
        if prediction is None:
            reason = model.skip_reason(match) or "model_returned_none"
            code = reason.split(":", 1)[0]
            skipped_by_reason[code] = skipped_by_reason.get(code, 0) + 1
            skips.append(
                {
                    "match_id": match.id,
                    "player_a": names.get(match.player_a_id, match.player_a_id),
                    "player_b": names.get(match.player_b_id, match.player_b_id),
                    "kickoff_at": match.scheduled_start_at.isoformat(),
                    "status": match.status,
                    "reason": reason,
                }
            )
            continue
        probabilities = prediction.scoreline_probabilities
        rows.append(
            {
                "match_id": match.id,
                "kickoff_at": match.scheduled_start_at.isoformat(),
                "status": match.status,
                "player_a": names.get(match.player_a_id, match.player_a_id),
                "player_b": names.get(match.player_b_id, match.player_b_id),
                "best_of": prediction.best_of,
                "p_match_a": round(prediction.p_match_a, 4),
                "p_set_a": round(prediction.p_set_a, 4),
                "p_2_0": round(probabilities["2-0"], 4),
                "p_2_1": round(probabilities["2-1"], 4),
                "p_1_2": round(probabilities["1-2"], 4),
                "p_0_2": round(probabilities["0-2"], 4),
                "most_likely_scoreline": prediction.most_likely_scoreline(),
                "expected_sets": round(prediction.expected_sets, 3),
                "expected_total_games": round(prediction.expected_total_games, 2),
            }
        )

    payload: dict[str, Any] = {
        "command": "set-score",
        "model_version": version,
        "today": str(day),
        "history_matches": len(history),
        # Only clean matches with parseable sets can inform the fit; the raw
        # finished count overstates how much the model actually learned from.
        "history_clean_matches": sum(
            1 for match in history if match.counts_for_strength
        ),
        "slate_matches": len(targets),
        "predicted": len(rows),
        "skipped": len(skips),
        "skipped_by_reason": dict(sorted(skipped_by_reason.items())),
        "sufficiency": {
            "min_prior_matches": args.min_prior_matches,
            "min_prior_sets": args.min_prior_sets,
        },
        "live_orders": LIVE_ORDERS_ENABLED,
        "tennis_live_orders": False,
        "persisted": False,
        "note": (
            "Set-score distributions are diagnostics — Kalshi has no primary "
            "per-set market and these are not trade signals."
        ),
        "predictions": rows,
    }
    if args.include_skips:
        payload["skips"] = skips
    if args.csv:
        payload["csv"] = _write_set_score_csv(rows, args.csv)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({**payload, "skips": skips}, sort_keys=True, default=str),
            encoding="utf-8",
        )
        payload["json_out"] = str(target)
    return payload


def _write_set_score_csv(rows: list[dict[str, Any]], path: str) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(_SET_SCORE_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return str(target)


def _load_match_rows_for_review(client: Any) -> list[dict[str, Any]]:
    """Load match id / sides / winner fields for prediction review joins."""
    rows: list[dict[str, Any]] = []
    start = 0
    page = 1000
    while True:
        result = (
            client.table("tennis_matches")
            .select("id,status,player_a_id,player_b_id,winner_player_id,scheduled_start_at")
            .range(start, start + page - 1)
            .execute()
        )
        batch = list(getattr(result, "data", None) or [])
        rows.extend(batch)
        if len(batch) < page:
            break
        start += page
    return rows


def _load_match_details(client: Any, match_ids: list[str]) -> list[dict[str, Any]]:
    if not match_ids:
        return []
    # Fake client / PostgREST: load all and filter (pagination via repo pattern).
    rows: list[dict[str, Any]] = []
    start = 0
    page = 1000
    wanted = set(match_ids)
    while True:
        result = (
            client.table("tennis_matches")
            .select(
                "id,season,status,surface,winner_player_id,is_retirement,is_walkover"
            )
            .range(start, start + page - 1)
            .execute()
        )
        batch = list(getattr(result, "data", None) or [])
        rows.extend(row for row in batch if str(row.get("id")) in wanted)
        if len(batch) < page:
            break
        start += page
    return rows


def _mapping_from_row(row: dict[str, Any]) -> TennisMarketMatchMapping:
    candidates = row.get("candidate_match_ids") or []
    return TennisMarketMatchMapping(
        market_ticker=str(row["market_ticker"]),
        mapping_status=row["mapping_status"],  # type: ignore[arg-type]
        series_ticker=row.get("series_ticker"),
        match_id=str(row["match_id"]) if row.get("match_id") else None,
        contract_type=row.get("contract_type"),
        contract_outcome=row.get("contract_outcome"),  # type: ignore[arg-type]
        candidate_match_ids=tuple(str(x) for x in candidates),
        mapping_note=row.get("mapping_note"),
        is_primary=True,
    )


def _parse_today(value: str) -> date:
    return date.fromisoformat(value)


def _parse_dt(value: object) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


if __name__ == "__main__":
    raise SystemExit(main())
