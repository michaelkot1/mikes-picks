"""CLI for tennis historical backfill (dry-run; live blocked until coverage)."""

from __future__ import annotations

import argparse
import json
import sys

from logging_config import configure_logging, get_logger
from tennis.ingestion.pipeline import DEFAULT_BACKFILL_SEASONS, run_backfill_from_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tennis.ingestion.cli",
        description=(
            "Backfill Kalshi-relevant tennis singles (ATP/WTA + Challenger) "
            "from LiveTennisAPI into Supabase. "
            "Live writes stay blocked until coverage sign-off."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    backfill = sub.add_parser("backfill", help="Fetch and upsert tennis seasons")
    backfill.add_argument(
        "--seasons",
        default=f"{DEFAULT_BACKFILL_SEASONS[0]}-{DEFAULT_BACKFILL_SEASONS[-1]}",
        help="Single season (2024) or inclusive range (2024-2025).",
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

    if args.command == "backfill":
        try:
            summary = run_backfill_from_settings(
                season_spec=args.seasons,
                dry_run=args.dry_run,
                include_rankings=args.include_rankings,
                allow_live=args.allow_live,
            )
        except Exception as exc:  # noqa: BLE001 - CLI boundary
            logger.error(
                "Tennis backfill failed (%s). Align .env with .env.example and retry.",
                type(exc).__name__,
            )
            return 1
        print(json.dumps(summary.model_dump(), sort_keys=True))
        if summary.live_blocked:
            return 2
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
