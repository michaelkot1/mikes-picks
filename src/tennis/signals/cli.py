"""Tennis signals CLI: edges (today-only), paper, report — no live execute (T5-4).

Ops edges path defaults to **UTC today** mapped markets/matches (same
discipline as ``tennis.markets map-active`` / ``snapshot-today``). Pass
``--all-open`` only for deliberate historical scoring. Paper replay may use
a fixture window independent of today-only.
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
    compute_edge,
    edges_for_snapshots,
)
from tennis.signals.paper import PaperConfig, PaperSimulator
from tennis.signals.predict import (
    DEFAULT_PAPER_MODEL_VERSION,
    prediction_from_row,
)
from tennis.signals.report import build_paper_report, empty_paper_report
from tennis.signals.repository import TennisSignalRepository

# Live order placement is intentionally absent from this CLI (T5-4).
LIVE_ORDERS_ENABLED = False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tennis.signals",
        description=(
            "Tennis edge computation, paper trading, and paper report. "
            "No execute / live-order subcommand (T5-4)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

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
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client: Any = None,
    settings: Settings | None = None,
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
        result = _dispatch(args, settings, client)
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(
            f"tennis.signals {args.command} failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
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
    args: argparse.Namespace, settings: Settings, client: Any
) -> dict[str, Any]:
    if args.command == "edges":
        return _run_edges(args, settings, client)
    if args.command == "paper":
        return _run_paper(args, settings, client)
    if args.command == "report":
        return _run_report(args, client)
    raise ValueError(f"unknown command {args.command}")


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
