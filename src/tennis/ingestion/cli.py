"""CLI for tennis ingestion: Kalshi slate (default ops) and optional backfill."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from logging_config import configure_logging, get_logger
from tennis.ingestion.pipeline import DEFAULT_BACKFILL_SEASONS, run_backfill_from_settings
from tennis.ingestion.slate import run_slate_from_settings


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date {value!r} (use YYYY-MM-DD)") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tennis.ingestion",
        description=(
            "Ingest Kalshi-relevant tennis singles into Supabase. "
            "Default ops path: ``slate`` (today's bettable Kalshi players). "
            "Use ``backfill`` for broader season/range loads."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    slate = sub.add_parser(
        "slate",
        help="Kalshi-first ingest for open KXATPMATCH/KXWTAMATCH players",
    )
    slate.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch+normalize and count upserts without writing to Supabase.",
    )
    slate.add_argument(
        "--allow-live",
        action="store_true",
        help="Override the coverage gate and write to Supabase.",
    )
    slate.add_argument(
        "--from",
        dest="date_from",
        type=_parse_date,
        help="History window start (YYYY-MM-DD). Default: ~60 days or 2026-04-01.",
    )
    slate.add_argument(
        "--to",
        dest="date_to",
        type=_parse_date,
        help="History window end (YYYY-MM-DD). Default: today.",
    )
    slate.add_argument(
        "--history-days",
        type=int,
        default=60,
        help="Days of history when --from/--to omitted (default: 60).",
    )

    backfill = sub.add_parser("backfill", help="Fetch and upsert tennis seasons or date range")
    backfill.add_argument(
        "--seasons",
        default=f"{DEFAULT_BACKFILL_SEASONS[0]}-{DEFAULT_BACKFILL_SEASONS[-1]}",
        help="Single season (2024) or inclusive range (2024-2025).",
    )
    backfill.add_argument(
        "--from",
        dest="date_from",
        type=_parse_date,
        help="Override season window start (YYYY-MM-DD).",
    )
    backfill.add_argument(
        "--to",
        dest="date_to",
        type=_parse_date,
        help="Override season window end (YYYY-MM-DD).",
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch+normalize and count upserts without writing to Supabase.",
    )
    backfill.add_argument(
        "--include-rankings",
        action="store_true",
        help="Also fetch current ATP/WTA standings during the run.",
    )
    backfill.add_argument(
        "--allow-live",
        action="store_true",
        help=(
            "Override the coverage gate and write to Supabase. "
            "Owner-only after T0-4 coverage is confirmed."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    logger = get_logger("tennis.ingestion.cli")
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "slate":
            summary = run_slate_from_settings(
                dry_run=args.dry_run,
                allow_live=args.allow_live,
                date_from=args.date_from,
                date_to=args.date_to,
                history_days=args.history_days,
            )
        elif args.command == "backfill":
            summary = run_backfill_from_settings(
                season_spec=args.seasons,
                date_from=args.date_from,
                date_to=args.date_to,
                dry_run=args.dry_run,
                include_rankings=args.include_rankings,
                allow_live=args.allow_live,
            )
        else:
            parser.error(f"unknown command: {args.command}")
            return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        detail = str(exc).strip().replace("\n", " ")[:240]
        logger.error(
            "Tennis ingest failed (%s: %s). Align .env with .env.example and retry.",
            type(exc).__name__,
            detail or "(no message)",
        )
        return 1

    print(json.dumps(summary.model_dump(), sort_keys=True))
    if summary.live_blocked:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
