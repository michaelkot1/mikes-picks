"""CLI for MLS historical backfill (dry-run and live upsert)."""

from __future__ import annotations

import argparse
import json
import sys

from ingestion.pipeline import DEFAULT_BACKFILL_SEASONS, run_backfill_from_settings
from logging_config import configure_logging, get_logger


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ingestion.cli",
        description="Backfill MLS fixtures from Bzzoiro Sports Data into Supabase.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    backfill = sub.add_parser("backfill", help="Fetch and upsert MLS seasons")
    backfill.add_argument(
        "--seasons",
        default=f"{DEFAULT_BACKFILL_SEASONS[0]}-{DEFAULT_BACKFILL_SEASONS[-1]}",
        help=(
            "Single season (2025) or inclusive range (2025-2026). "
            "Default: provider-available MLS seasons (currently 2025-2026)."
        ),
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch+normalize and count upserts without writing to Supabase.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    logger = get_logger("ingestion.cli")
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "backfill":
        try:
            summary = run_backfill_from_settings(
                season_spec=args.seasons,
                dry_run=args.dry_run,
            )
        except Exception as exc:  # noqa: BLE001 - CLI boundary
            # Do not log exception details: pydantic ValidationError can include
            # partial secret values from the env input dump.
            logger.error(
                "Backfill failed (%s). Align .env with .env.example and retry.",
                type(exc).__name__,
            )
            return 1
        print(json.dumps(summary.model_dump(), sort_keys=True))
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
