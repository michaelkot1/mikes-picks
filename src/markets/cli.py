"""Market-layer CLI: historical backfill, auth smoke, discovery, snapshots,
and market↔match mapping. Output is JSON on stdout; errors print only the
exception type so secrets can never leak through messages."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from typing import Any, Iterable

from markets.archive import (
    DEFAULT_INTERVAL_MINUTES,
    DEFAULT_LOOKBACK_HOURS,
    archive_mapped_candlesticks,
)
from markets.discovery import DiscoveredMarket, discover_mls_markets
from markets.kalshi import KalshiClient, KalshiHistoricalClient
from markets.mapping import resolve_markets
from markets.models import MarketMatchMapping
from markets.repository import MarketRepository
from settings import Settings, load_settings

# Per-match 1X2 series used by the prediction board (see PLAN.md § Kalshi).
_GAME_SERIES_TICKER = "KXMLSGAME"
_PROP_SERIES_TICKERS = frozenset({"KXMLSBTTS", "KXMLSTOTAL"})
_SETTLED_SERIES_TICKERS = frozenset({_GAME_SERIES_TICKER}) | _PROP_SERIES_TICKERS
_ONE_X_TWO_TYPES = frozenset({"team_win", "draw"})
_GAME_INVENTORY_STATUSES = ("unopened", "open", "settled")
_SETTLED_MAP_STATUSES = ("settled",)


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
    sub.add_parser(
        "exchange-status",
        help="GET /exchange/status (exchange_active / trading_active)",
    )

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

    sub.add_parser(
        "map-settled",
        help=(
            "discover settled KXMLSGAME 1X2 + KXMLSBTTS + KXMLSTOTAL markets "
            "and persist mappings (default status=settled only)"
        ),
    )

    archive = sub.add_parser(
        "archive-settled",
        help=(
            "bulk candlestick archive for mapped settled KXMLSGAME 1X2 "
            f"(default interval={DEFAULT_INTERVAL_MINUTES}m; end clamped "
            "strictly before kickoff)"
        ),
    )
    archive.add_argument(
        "--interval",
        type=int,
        choices=(1, 60, 1440),
        default=DEFAULT_INTERVAL_MINUTES,
        help=f"candlestick period_interval minutes (default {DEFAULT_INTERVAL_MINUTES})",
    )
    archive.add_argument(
        "--lookback-hours",
        type=int,
        default=DEFAULT_LOOKBACK_HOURS,
        help=(
            "hours of pre-kickoff history to request "
            f"(default {DEFAULT_LOOKBACK_HOURS})"
        ),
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
    if args.command == "exchange-status":
        with _kalshi_client(settings) as client:
            return _summarize_exchange_status(client.get_exchange_status())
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
    if args.command == "map-settled":
        return _run_map_settled(settings)
    if args.command == "archive-settled":
        return _run_archive_settled(args, settings)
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
        game_inventory = _count_series_by_status(
            client,
            series_ticker=_GAME_SERIES_TICKER,
            statuses=_GAME_INVENTORY_STATUSES,
        )
    mappings = resolve_markets(
        markets,
        matches=repository.load_matches(),
        aliases=repository.load_team_aliases(),
    )
    repository.upsert_mappings(mappings)
    return summarize_map_active(
        markets,
        mappings,
        game_series_inventory=game_inventory,
    )


def _run_map_settled(settings: Settings) -> dict[str, Any]:
    """Map settled KXMLSGAME 1X2 plus BTTS/totals (spreads still out of scope)."""
    from markets.props import summarize_prop_mapping_coverage

    repository = _repository(settings)
    with _kalshi_client(settings) as client:
        discovered = discover_mls_markets(client, statuses=_SETTLED_MAP_STATUSES)
        game_inventory = _count_series_by_status(
            client,
            series_ticker=_GAME_SERIES_TICKER,
            statuses=_GAME_INVENTORY_STATUSES,
        )
    markets = [
        market
        for market in discovered
        if (
            (
                market.series_ticker == _GAME_SERIES_TICKER
                and market.contract_type in _ONE_X_TWO_TYPES
            )
            or market.series_ticker in _PROP_SERIES_TICKERS
        )
    ]
    mappings = resolve_markets(
        markets,
        matches=repository.load_matches(),
        aliases=repository.load_team_aliases(),
    )
    repository.upsert_mappings(mappings)
    summary = summarize_map_settled(
        markets,
        mappings,
        game_series_inventory=game_inventory,
    )
    summary["status_filter"] = list(_SETTLED_MAP_STATUSES)
    summary["series_filter"] = sorted(_SETTLED_SERIES_TICKERS)
    summary["prop_coverage"] = summarize_prop_mapping_coverage(mappings)
    return summary


def _run_archive_settled(
    args: argparse.Namespace, settings: Settings
) -> dict[str, Any]:
    repository = _repository(settings)
    mappings = repository.load_mapped_1x2_mappings()
    matches_by_id = {row.id: row for row in repository.load_matches()}
    # Prefer signed client (retries) so live→historical candle routing is resilient.
    with _kalshi_client(settings) as auth:
        client = KalshiHistoricalClient(auth=auth)
        return archive_mapped_candlesticks(
            client=client,
            repository=repository,
            mappings=mappings,
            matches_by_id=matches_by_id,
            interval_minutes=args.interval,
            lookback_hours=args.lookback_hours,
            series_ticker=_GAME_SERIES_TICKER,
        )


def summarize_map_active(
    markets: Iterable[DiscoveredMarket],
    mappings: Iterable[MarketMatchMapping],
    *,
    game_series_inventory: dict[str, int] | None = None,
    game_series_ticker: str = _GAME_SERIES_TICKER,
) -> dict[str, Any]:
    """JSON-friendly map-active summary with actionable empty-inventory notes.

    Discovery defaults to ``status=open`` only. When mapped 1X2 is 0, the
    ``blocker`` field distinguishes Kalshi inventory gaps from mapping bugs
    (aliases / fixture dates) so exit loops stay short.
    """
    market_list = list(markets)
    mapping_list = list(mappings)
    by_series = dict(Counter(m.series_ticker for m in market_list))
    by_status: dict[str, int] = {}
    for mapping in mapping_list:
        by_status[mapping.mapping_status] = by_status.get(mapping.mapping_status, 0) + 1
    mapped_1x2 = sum(
        1
        for mapping in mapping_list
        if mapping.mapping_status == "mapped"
        and mapping.contract_type in _ONE_X_TWO_TYPES
        and mapping.contract_outcome is not None
    )
    inventory = dict(game_series_inventory or {})
    game_open_discovered = by_series.get(game_series_ticker, 0)
    return {
        "markets_discovered": len(market_list),
        "mappings_upserted": len(mapping_list),
        "by_status": by_status,
        "by_series": by_series,
        "mapped_1x2": mapped_1x2,
        "game_series_ticker": game_series_ticker,
        "game_series_open_discovered": game_open_discovered,
        "game_series_inventory": inventory,
        "blocker": _map_active_blocker(
            mapped_1x2=mapped_1x2,
            game_open_discovered=game_open_discovered,
            inventory=inventory,
            game_series_ticker=game_series_ticker,
        ),
        "unmapped_tickers": [
            m.market_ticker for m in mapping_list if m.mapping_status == "unmapped"
        ],
        "ambiguous_tickers": [
            m.market_ticker for m in mapping_list if m.mapping_status == "ambiguous"
        ],
    }


def summarize_map_settled(
    markets: Iterable[DiscoveredMarket],
    mappings: Iterable[MarketMatchMapping],
    *,
    game_series_inventory: dict[str, int] | None = None,
    game_series_ticker: str = _GAME_SERIES_TICKER,
) -> dict[str, Any]:
    """JSON-friendly map-settled summary; unmapped tickers are always listed."""
    market_list = list(markets)
    mapping_list = list(mappings)
    by_series = dict(Counter(m.series_ticker for m in market_list))
    by_status: dict[str, int] = {}
    for mapping in mapping_list:
        by_status[mapping.mapping_status] = by_status.get(mapping.mapping_status, 0) + 1
    mapped_1x2 = sum(
        1
        for mapping in mapping_list
        if mapping.mapping_status == "mapped"
        and mapping.contract_type in _ONE_X_TWO_TYPES
        and mapping.contract_outcome is not None
    )
    inventory = dict(game_series_inventory or {})
    settled_discovered = by_series.get(game_series_ticker, 0)
    return {
        "markets_discovered": len(market_list),
        "mappings_upserted": len(mapping_list),
        "by_status": by_status,
        "by_series": by_series,
        "mapped_1x2": mapped_1x2,
        "game_series_ticker": game_series_ticker,
        "game_series_settled_discovered": settled_discovered,
        "game_series_inventory": inventory,
        "blocker": _map_settled_blocker(
            mapped_1x2=mapped_1x2,
            settled_discovered=settled_discovered,
            inventory=inventory,
            game_series_ticker=game_series_ticker,
        ),
        "unmapped_tickers": [
            m.market_ticker for m in mapping_list if m.mapping_status == "unmapped"
        ],
        "ambiguous_tickers": [
            m.market_ticker for m in mapping_list if m.mapping_status == "ambiguous"
        ],
    }


def _map_settled_blocker(
    *,
    mapped_1x2: int,
    settled_discovered: int,
    inventory: dict[str, int],
    game_series_ticker: str,
) -> str | None:
    if mapped_1x2 > 0:
        return None
    settled_count = inventory.get("settled")
    if settled_discovered == 0 and (settled_count is None or settled_count == 0):
        return (
            f"no_settled_{game_series_ticker.lower()}_markets: Kalshi returned "
            f"0 settled {game_series_ticker} 1X2 markets for this window"
        )
    if settled_discovered == 0:
        return (
            f"no_{game_series_ticker.lower()}_in_settled_discovery: inventory "
            f"shows settled={settled_count} but discovery filter returned none"
        )
    return (
        f"{game_series_ticker.lower()}_settled_present_but_unmapped: settled "
        f"{game_series_ticker} markets exist but none mapped to fixtures — "
        "check team aliases and kickoff dates in Supabase"
    )


def _map_active_blocker(
    *,
    mapped_1x2: int,
    game_open_discovered: int,
    inventory: dict[str, int],
    game_series_ticker: str,
) -> str | None:
    if mapped_1x2 > 0:
        return None
    open_count = inventory.get("open")
    unopened_count = inventory.get("unopened")
    if open_count == 0 and unopened_count == 0:
        settled = inventory.get("settled")
        settled_note = f", settled={settled}" if settled is not None else ""
        return (
            f"no_open_{game_series_ticker.lower()}_markets: Kalshi has 0 "
            f"open/unopened {game_series_ticker} markets{settled_note}; "
            "board 1X2 mapping waits on new game markets (not a filter bug)"
        )
    if game_open_discovered == 0:
        return (
            f"no_{game_series_ticker.lower()}_in_open_discovery: open MLS "
            "markets exclude game 1X2; check series filter / status params"
        )
    return (
        f"{game_series_ticker.lower()}_present_but_unmapped: open "
        f"{game_series_ticker} markets exist but none mapped to fixtures — "
        "check team aliases and kickoff dates in Supabase"
    )


def _count_series_by_status(
    client: KalshiClient,
    *,
    series_ticker: str,
    statuses: tuple[str, ...],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for status in statuses:
        markets = client.paginate(
            "/markets",
            items_key="markets",
            params={"series_ticker": series_ticker, "status": status},
        )
        counts[status] = len(markets)
    return counts


def _summarize_exchange_status(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "exchange_active": payload.get("exchange_active"),
        "trading_active": payload.get("trading_active"),
        "intra_exchange_transfers_active": payload.get(
            "intra_exchange_transfers_active"
        ),
        "exchange_estimated_resume_time": payload.get(
            "exchange_estimated_resume_time"
        ),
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
