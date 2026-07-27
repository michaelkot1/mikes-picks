"""Tennis market-layer CLI: discovery, today-only map, today-only snapshots.

Output is JSON on stdout; errors print only the exception type so secrets
never leak through messages.

**Today-only default:** ``map-active`` and ``snapshot-today`` filter Kalshi
markets to the UTC calendar date embedded in the event ticker unless
``--all-open`` is passed. Discovery itself may still summarize all open
markets for observability.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any

from markets.kalshi import KalshiClient
from settings import Settings, load_settings
from tennis.markets.discovery import (
    TENNIS_SERIES,
    discover_tennis_markets,
    filter_discovered_for_utc_today,
    run_discovery,
)
from tennis.markets.mapping import resolve_markets
from tennis.markets.models import TennisMarketMatchMapping
from tennis.markets.repository import TennisMarketRepository


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tennis.markets")
    sub = parser.add_subparsers(dest="command", required=True)

    discover = sub.add_parser(
        "discover",
        help="enumerate open KXATPMATCH/KXWTAMATCH markets (all open by default)",
    )
    discover.add_argument(
        "--fixture",
        action="store_true",
        help="write fixture artifact via run_discovery (no live calls required)",
    )
    discover.add_argument(
        "--out",
        type=str,
        default=None,
        help="optional path to refresh docs/tennis/m4_market_discovery.json",
    )
    discover.add_argument(
        "--today-only",
        action="store_true",
        help="also filter typed markets to UTC today (artifact still all-open)",
    )

    map_active = sub.add_parser(
        "map-active",
        help="map today's open tennis markets → tennis_matches (today-only default)",
    )
    map_active.add_argument(
        "--all-open",
        action="store_true",
        help="map all open markets (disable today-only UTC filter)",
    )
    map_active.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
    )
    map_active.add_argument(
        "--list-unmapped",
        action="store_true",
        help=(
            "include unmapped/ambiguous yes_sub_title details for alias "
            "remediation (flag only — does not invent aliases)"
        ),
    )

    snap = sub.add_parser(
        "snapshot-today",
        help="live snapshots for today's open tennis markets (today-only default)",
    )
    snap.add_argument(
        "--all-open",
        action="store_true",
        help="snapshot all open markets (disable today-only UTC filter)",
    )
    snap.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
        result = _dispatch(args, settings)
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(
            f"tennis.markets {args.command} failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


def _dispatch(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    if args.command == "discover":
        return _run_discover(args, settings)
    if args.command == "map-active":
        return _run_map_active(args, settings)
    if args.command == "snapshot-today":
        return _run_snapshot_today(args, settings)
    raise ValueError(f"unknown command {args.command}")


def _run_discover(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    if args.fixture or args.out is not None:
        from pathlib import Path

        from tennis.markets.discovery import DEFAULT_ARTIFACT

        artifact = run_discovery(settings, force_fixture=bool(args.fixture))
        out = Path(args.out) if args.out else DEFAULT_ARTIFACT
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return {
            "mode": artifact["mode"],
            "artifact": str(out),
            "primary_series": list(TENNIS_SERIES),
        }

    with _kalshi_client(settings) as client:
        markets = discover_tennis_markets(client, statuses=("open",))
    today = datetime.now(timezone.utc).date()
    if args.today_only:
        markets = filter_discovered_for_utc_today(markets, today=today)
    return {
        "markets": [m.to_record() for m in markets],
        "count": len(markets),
        "primary_count": sum(1 for m in markets if m.is_primary),
        "today_only": bool(args.today_only),
        "group_by_event_note": (
            "Group markets by event_ticker; each match typically has two "
            "binary YES contracts (one per player)."
        ),
    }


def _run_map_active(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    today_only = not bool(args.all_open)
    today = _parse_today(args.today)
    repository = _repository(settings)
    with _kalshi_client(settings) as client:
        markets = discover_tennis_markets(client, statuses=("open",))
    open_total = len(markets)
    today_filtered_markets = filter_discovered_for_utc_today(markets, today=today)
    today_filtered = len(today_filtered_markets)
    if today_only:
        markets = today_filtered_markets
    mappings = resolve_markets(
        markets,
        matches=repository.load_matches(today=today, today_only=today_only),
        aliases=repository.load_player_aliases(),
    )
    repository.upsert_mappings(mappings)
    result = summarize_map_active(
        markets,
        mappings,
        today_only=today_only,
        today=today,
        open_total=open_total,
        today_filtered=today_filtered,
    )
    if getattr(args, "list_unmapped", False):
        from tennis.markets.unmapped import (
            list_unmapped_yes_sub_titles,
            unique_unmapped_yes_sub_titles,
        )

        details = list_unmapped_yes_sub_titles(markets, mappings)
        result["unmapped_details"] = details
        result["unmapped_yes_sub_titles"] = unique_unmapped_yes_sub_titles(details)
    return result


def _run_snapshot_today(
    args: argparse.Namespace, settings: Settings
) -> dict[str, Any]:
    today_only = not bool(args.all_open)
    today = _parse_today(args.today)
    repository = _repository(settings)
    with _kalshi_client(settings) as client:
        markets = discover_tennis_markets(client, statuses=("open",))
        open_total = len(markets)
        today_filtered_markets = filter_discovered_for_utc_today(markets, today=today)
        today_filtered = len(today_filtered_markets)
        if today_only:
            markets = today_filtered_markets
        # Only snapshot primary match-winner markets in the ops path.
        markets = [m for m in markets if m.is_primary]
        mapped = {
            str(row["market_ticker"]): row.get("match_id")
            for row in repository.load_mappings()
            if row.get("mapping_status") == "mapped"
        }
        appended = 0
        failed: list[str] = []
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
        "today_only": today_only,
        "today": today.isoformat(),
        "open_total": open_total,
        "today_filtered": today_filtered,
        "markets_discovered": len(markets),
        "snapshots_appended": appended,
        "failed_tickers": failed,
    }


def summarize_map_active(
    markets: list[Any],
    mappings: list[TennisMarketMatchMapping],
    *,
    today_only: bool,
    today: date,
    open_total: int | None = None,
    today_filtered: int | None = None,
) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    for mapping in mappings:
        by_status[mapping.mapping_status] = by_status.get(mapping.mapping_status, 0) + 1
    by_series = dict(Counter(m.series_ticker for m in markets))
    result: dict[str, Any] = {
        "today_only": today_only,
        "today": today.isoformat(),
        "markets_discovered": len(markets),
        "mappings_upserted": len(mappings),
        "by_status": by_status,
        "by_series": by_series,
        "primary_markets": sum(1 for m in markets if getattr(m, "is_primary", True)),
        "unmapped_tickers": [
            m.market_ticker for m in mappings if m.mapping_status == "unmapped"
        ],
        "ambiguous_tickers": [
            m.market_ticker for m in mappings if m.mapping_status == "ambiguous"
        ],
    }
    if open_total is not None:
        result["open_total"] = open_total
    if today_filtered is not None:
        result["today_filtered"] = today_filtered
    return result


def _parse_today(value: str | None) -> date:
    if value:
        return date.fromisoformat(value)
    return datetime.now(timezone.utc).date()


def _kalshi_client(settings: Settings) -> KalshiClient:
    return KalshiClient(
        api_key_id=settings.kalshi_api_key.get_secret_value(),
        private_key_pem=settings.kalshi_private_key.get_secret_value(),
        base_url=settings.kalshi_api_base_url,
    )


def _repository(settings: Settings) -> TennisMarketRepository:
    from supabase import create_client

    client = create_client(
        settings.supabase_url,
        settings.supabase_secret_key.get_secret_value(),
    )
    return TennisMarketRepository(client)
