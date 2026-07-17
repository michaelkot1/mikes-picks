"""Market-layer CLI: historical backfill, auth smoke, discovery, snapshots,
and market↔match mapping. Output is JSON on stdout; errors print only the
exception type so secrets can never leak through messages."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from typing import Any

from markets.discovery import discover_mls_markets
from markets.kalshi import KalshiClient, KalshiHistoricalClient
from markets.mapping import resolve_markets
from markets.models import MarketMatchMapping
from markets.repository import MarketRepository
from settings import Settings, load_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m markets")
    sub = parser.add_subparsers(dest="command", required=True)

    historical = sub.add_parser(
        "historical", help="backfill archived candlesticks for one market"
    )
    historical.add_argument("--ticker", required=True)
    historical.add_argument("--series-ticker")
    historical.add_argument(
        "--start", required=True, help="ISO-8601 inclusive range start"
    )
    historical.add_argument("--end", required=True, help="ISO-8601 inclusive range end")
    historical.add_argument("--interval", type=int, choices=(1, 60, 1440), default=60)
    historical.add_argument(
        "--mapping-status",
        choices=("mapped", "unmapped", "ambiguous"),
        required=True,
    )
    historical.add_argument("--match-id")
    historical.add_argument("--candidate-match-id", action="append", default=[])
    historical.add_argument("--mapping-note")

    sub.add_parser("auth-smoke", help="authenticated GET /portfolio/balance")

    discover = sub.add_parser("discover", help="enumerate MLS markets")
    discover.add_argument(
        "--status",
        action="append",
        default=None,
        help="market status filter (repeatable); default: open",
    )
    discover.add_argument("--output", choices=("json",), default="json")

    snapshot = sub.add_parser("snapshot", help="live snapshot for one market")
    snapshot.add_argument("--ticker", required=True)
    snapshot.add_argument("--match-id")

    sub.add_parser(
        "snapshot-all", help="live snapshots for all discovered MLS markets"
    )

    sub.add_parser(
        "map-active",
        help="discover MLS markets and persist market-match mappings",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
        result = _dispatch(args, settings)
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(f"markets {args.command} failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


def _dispatch(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    if args.command == "historical":
        return _run_historical(args, settings)
    if args.command == "auth-smoke":
        with _kalshi_client(settings) as client:
            return client.smoke_authenticated()
    if args.command == "discover":
        statuses = tuple(args.status) if args.status else ("open",)
        with _kalshi_client(settings) as client:
            markets = discover_mls_markets(client, statuses=statuses)
        return {
            "markets": [market.to_record() for market in markets],
            "count": len(markets),
        }
    if args.command == "snapshot":
        return _run_snapshot(args, settings)
    if args.command == "snapshot-all":
        return _run_snapshot_all(settings)
    if args.command == "map-active":
        return _run_map_active(settings)
    raise ValueError(f"unknown command {args.command}")


def _run_historical(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    mapping = MarketMatchMapping(
        market_ticker=args.ticker,
        series_ticker=args.series_ticker,
        match_id=args.match_id,
        mapping_status=args.mapping_status,
        candidate_match_ids=tuple(args.candidate_match_id),
        mapping_note=args.mapping_note,
    )
    snapshots = KalshiHistoricalClient(
        base_url=settings.kalshi_api_base_url
    ).fetch_candlesticks(
        ticker=args.ticker,
        start_at=_parse_datetime(args.start),
        end_at=_parse_datetime(args.end),
        interval_minutes=args.interval,
        match_id=args.match_id,
    )
    count = _repository(settings).append_snapshots(snapshots, mapping=mapping)
    return {
        "market_ticker": args.ticker,
        "mapping_status": args.mapping_status,
        "snapshots_appended": count,
    }


def _run_snapshot(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    repository = _repository(settings)
    match_id = args.match_id or _mapped_match_id(repository, args.ticker)
    with _kalshi_client(settings) as client:
        snapshot = client.fetch_live_snapshot(args.ticker, match_id=match_id)
    repository.append_live_snapshots([snapshot])
    return {
        "market_ticker": snapshot.market_ticker,
        "match_id": snapshot.match_id,
        "observed_at": snapshot.to_record()["observed_at"],
        "yes_bid": None if snapshot.yes_bid is None else str(snapshot.yes_bid),
        "yes_ask": None if snapshot.yes_ask is None else str(snapshot.yes_ask),
        "snapshots_appended": 1,
    }


def _run_snapshot_all(settings: Settings) -> dict[str, Any]:
    repository = _repository(settings)
    mapped = {
        str(row["market_ticker"]): row.get("match_id")
        for row in repository.load_mappings()
        if row.get("mapping_status") == "mapped"
    }
    appended = 0
    failed: list[str] = []
    with _kalshi_client(settings) as client:
        markets = discover_mls_markets(client, statuses=("open",))
        for market in markets:
            try:
                snapshot = client.fetch_live_snapshot(
                    market.market_ticker,
                    match_id=mapped.get(market.market_ticker),
                )
            except Exception:  # noqa: BLE001 - keep snapshotting other markets
                failed.append(market.market_ticker)
                continue
            appended += repository.append_live_snapshots([snapshot])
    return {
        "markets_discovered": len(markets),
        "snapshots_appended": appended,
        "failed_tickers": failed,
    }


def _run_map_active(settings: Settings) -> dict[str, Any]:
    repository = _repository(settings)
    with _kalshi_client(settings) as client:
        markets = discover_mls_markets(client, statuses=("open",))
    mappings = resolve_markets(
        markets,
        matches=repository.load_matches(),
        aliases=repository.load_team_aliases(),
    )
    repository.upsert_mappings(mappings)
    by_status: dict[str, int] = {}
    for mapping in mappings:
        by_status[mapping.mapping_status] = by_status.get(mapping.mapping_status, 0) + 1
    return {
        "markets_discovered": len(markets),
        "mappings_upserted": len(mappings),
        "by_status": by_status,
        "unmapped_tickers": [
            m.market_ticker for m in mappings if m.mapping_status == "unmapped"
        ],
        "ambiguous_tickers": [
            m.market_ticker for m in mappings if m.mapping_status == "ambiguous"
        ],
    }


def _kalshi_client(settings: Settings) -> KalshiClient:
    return KalshiClient(
        api_key_id=settings.kalshi_api_key.get_secret_value(),
        private_key_pem=settings.kalshi_private_key.get_secret_value(),
        base_url=settings.kalshi_api_base_url,
    )


def _repository(settings: Settings) -> MarketRepository:
    from supabase import create_client

    client = create_client(
        settings.supabase_url,
        settings.supabase_secret_key.get_secret_value(),
    )
    return MarketRepository(client)


def _mapped_match_id(repository: MarketRepository, ticker: str) -> str | None:
    for row in repository.load_mappings():
        if row.get("market_ticker") == ticker and row.get("mapping_status") == "mapped":
            value = row.get("match_id")
            return str(value) if value else None
    return None


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return parsed
