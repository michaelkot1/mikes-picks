"""Tennis signals CLI: board, edges, paper, report, review, gated execute.

Board (T6-2) fits the best calibrated model on finished history, scores
today's scheduled mapped matches, and renders a BUY/PASS decision table.
Ops edges / execute paths default to **exact UTC today** mapped
markets/matches (aligned with slate ingest). ``load_matches(today_only=True)``
still uses a today∪today+1 window for map/board discovery; execute applies
an additional exact-UTC-today filter. Pass ``--all-open`` only for deliberate
historical scoring. Paper replay may use a fixture window independent of
today-only. Review (T8-5) scores **all** persisted predictions vs finished
outcomes (not only accepted paper trades). Live POSTs require
``tennis_live_orders=true`` (default false; independent of MLS
``live_orders``).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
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
    if args.command == "execute":
        return _run_execute(
            args, settings, client, kalshi_client=kalshi_client
        )
    raise ValueError(f"unknown command {args.command}")


def _run_board(
    args: argparse.Namespace, settings: Settings, client: Any
) -> dict[str, Any]:
    """T6-1/T6-2: fit on finished history, score today's scheduled mapped matches,
    render BUY/PASS board. Model fit uses only finished matches; predictions
    only for scheduled upcoming mapped matches (today_only default).
    """
    today = _parse_today(args.today) if args.today else datetime.now(timezone.utc).date()
    today_only = not bool(getattr(args, "all_open", False))
    market_repo = TennisMarketRepository(client)
    signal_repo = TennisSignalRepository(client)

    all_matches = _load_all_tennis_matches(client)
    finished = [m for m in all_matches if m.is_finished]

    from tennis.models.elo import CareerEloModel

    model = CareerEloModel()
    model.fit(finished)

    candidate_matches = market_repo.load_matches(today=today, today_only=today_only)
    if not today_only:
        # Avoid scoring the entire scheduled history under --all-open:
        # only matches that already have a mapped market.
        mapped_ids = {
            str(row["match_id"])
            for row in market_repo.load_mappings()
            if row.get("mapping_status") == "mapped" and row.get("match_id")
        }
        candidate_matches = [m for m in candidate_matches if m.id in mapped_ids]
    today_match_ids = {m.id for m in candidate_matches}
    # LiveTennis uses upcoming/live; legacy rows may say scheduled.
    _SCOREABLE = frozenset({"scheduled", "upcoming", "live"})
    scheduled = [m for m in candidate_matches if m.status in _SCOREABLE]
    scheduled_match_records = {
        m.id: TennisMatchRecord(
            id=m.id,
            season=m.scheduled_start_at.year,
            scheduled_start_at=m.scheduled_start_at,
            player_a_id=m.player_a_id,
            player_b_id=m.player_b_id,
            status=m.status,
        )
        for m in scheduled
    }

    from tennis.backtest.harness import PredictionRecord

    predictions = []
    for match_record in scheduled_match_records.values():
        prob_a = model.predict_proba(match_record)
        if prob_a is None:
            continue
        pred_record = PredictionRecord(
            fold_key="board",
            fold_index=0,
            season=match_record.season,
            match_id=match_record.id,
            scheduled_start_at=match_record.scheduled_start_at,
            prob_a=prob_a,
            outcome_a=0,
        )
        predictions.append(
            prediction_from_record(
                pred_record,
                model_version=model.model_version,
                source_run_key="board",
            )
        )

    if args.persist and predictions:
        signal_repo.upsert_predictions(predictions)

    pred_by_match = {p.match_id: p for p in predictions}

    mappings = [
        _mapping_from_row(row)
        for row in market_repo.load_mappings()
        if row.get("mapping_status") == "mapped"
    ]
    mappings = [m for m in mappings if m.match_id in today_match_ids]

    player_names = _player_display_names(client)
    policy = EntryPolicy.from_settings(settings)

    board_rows: list[TennisBoardRow] = []
    for prediction in sorted(predictions, key=lambda p: (p.kickoff_at, p.match_id)):
        match_record = scheduled_match_records.get(prediction.match_id)
        if match_record is None:
            continue
        player_a_name = player_names.get(match_record.player_a_id, match_record.player_a_id[:8])
        player_b_name = player_names.get(match_record.player_b_id, match_record.player_b_id[:8])
        kickoff = prediction.kickoff_at.isoformat()

        match_mappings = [m for m in mappings if m.match_id == prediction.match_id]
        if not match_mappings:
            board_rows.append(
                TennisBoardRow(
                    match_id=prediction.match_id,
                    player_a=player_a_name,
                    player_b=player_b_name,
                    kickoff_at=kickoff,
                    contract_outcome="—",
                    market_ticker="",
                    model_probability=prediction.p_player_a,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision="PASS",
                    reason="no_mapped_market",
                )
            )
            continue

        for mapping in sorted(match_mappings, key=lambda m: m.contract_outcome or ""):
            board_rows.append(
                _board_row_tennis(
                    prediction=prediction,
                    mapping=mapping,
                    market_repo=market_repo,
                    settings=settings,
                    policy=policy,
                    player_a=player_a_name,
                    player_b=player_b_name,
                    kickoff=kickoff,
                )
            )

    buy_count = sum(1 for row in board_rows if row.decision == "BUY")
    csv_path = None
    if args.csv:
        csv_path = write_board_csv(board_rows, args.csv)

    payload: dict[str, Any] = {
        "command": "board",
        "model_version": model.model_version,
        "today": str(today),
        "today_only": today_only,
        "today_rule": "exact_utc_today" if today_only else "all_open",
        "rows": len(board_rows),
        "buy_count": buy_count,
        "pass_count": len(board_rows) - buy_count,
        "finished_train": len(finished),
        "scheduled_scored": len(predictions),
        "entry_policy": policy.to_payload(),
        "live_orders": LIVE_ORDERS_ENABLED,
        "tennis_live_orders": bool(settings.tennis_live_orders),
        "persisted": bool(args.persist),
        "note": "BUY is an EntryPolicy indicator only — not a trade command.",
        "board": [row.to_dict() for row in board_rows],
    }
    if csv_path is not None:
        payload["csv"] = csv_path
    if not getattr(args, "no_table", False):
        payload["table"] = format_board_table(board_rows)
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
    snaps = market_repo.load_snapshots_for_ticker(mapping.market_ticker)
    snapshot = latest_prekickoff_snapshot(snaps, kickoff_at=prediction.kickoff_at)
    uncertainty = float(settings.signal_uncertainty_margin)
    if snapshot is None:
        return TennisBoardRow(
            match_id=prediction.match_id,
            player_a=player_a,
            player_b=player_b,
            kickoff_at=kickoff,
            contract_outcome=mapping.contract_outcome or "—",
            market_ticker=mapping.market_ticker,
            model_probability=(
                prediction.probability_for(mapping.contract_outcome)
                if mapping.contract_outcome
                else None
            ),
            break_even=None,
            edge=None,
            conservative_edge=None,
            decision="PASS",
            reason="no_prekickoff_snapshot",
        )
    try:
        edge = compute_board_edge(
            prediction=prediction,
            mapping=mapping,
            snapshot=snapshot,
            uncertainty=uncertainty,
        )
    except EdgeComputationError as exc:
        return TennisBoardRow(
            match_id=prediction.match_id,
            player_a=player_a,
            player_b=player_b,
            kickoff_at=kickoff,
            contract_outcome=mapping.contract_outcome or "—",
            market_ticker=mapping.market_ticker,
            model_probability=None,
            break_even=None,
            edge=None,
            conservative_edge=None,
            decision="PASS",
            reason=f"edge_error:{type(exc).__name__}",
        )
    signal = policy.evaluate(edge)
    return TennisBoardRow(
        match_id=prediction.match_id,
        player_a=player_a,
        player_b=player_b,
        kickoff_at=kickoff,
        contract_outcome=edge.contract_outcome,
        market_ticker=edge.market_ticker,
        model_probability=edge.model_probability,
        break_even=float(edge.break_even_probability),
        edge=edge.edge,
        conservative_edge=edge.conservative_edge,
        decision="BUY" if signal.should_enter else "PASS",
        reason=signal.reason,
    )


def _load_all_tennis_matches(client: Any) -> list[TennisMatchRecord]:
    """Load all tennis_matches rows as TennisMatchRecord for model fitting."""
    rows: list[dict[str, Any]] = []
    start = 0
    page = 1000
    while True:
        result = (
            client.table("tennis_matches")
            .select("*")
            .range(start, start + page - 1)
            .execute()
        )
        batch = list(getattr(result, "data", None) or [])
        rows.extend(batch)
        if len(batch) < page:
            break
        start += page
    return [
        TennisMatchRecord(
            id=str(row["id"]),
            season=int(row.get("season") or _parse_dt_safe(row["scheduled_start_at"]).year),
            scheduled_start_at=_parse_dt_safe(row["scheduled_start_at"]),
            player_a_id=str(row["player_a_id"]),
            player_b_id=str(row["player_b_id"]),
            status=str(row.get("status") or "unknown"),
            surface=row.get("surface"),
            winner_player_id=(
                str(row["winner_player_id"]) if row.get("winner_player_id") else None
            ),
            is_retirement=bool(row.get("is_retirement") or False),
            is_walkover=bool(row.get("is_walkover") or False),
        )
        for row in rows
    ]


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
