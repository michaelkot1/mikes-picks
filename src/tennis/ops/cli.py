"""One-command paper-live demo ops wrapper (T-M8 / T8-2).

Runs for **today UTC** (or ``--today``) by default:

  slate → map-active → snapshot-today → board --persist → paper --persist --report

Pass ``--all-open`` when UTC-today event tokens are empty but open
tradeable markets remain (e.g. prior-day ``26JUL26`` tickers). Does **not**
change ``execute`` defaults. Paper only — never enables
``tennis_live_orders``. Career Elo board vs Kalshi mid is the demo signal.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from settings import Settings, load_settings


class MissingTennisCredentialsError(RuntimeError):
    """Raised when Kalshi or LiveTennis credentials are absent."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tennis.ops",
        description=(
            "Tennis ops wrappers. paper-demo runs today's UTC slate→map→"
            "snapshot→board→paper chain (no live orders)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser(
        "paper-demo",
        help=(
            "today-UTC paper-live demo: slate → map → snapshot → board "
            "--persist → paper --persist --report"
        ),
    )
    demo.add_argument(
        "--today",
        type=str,
        default=None,
        help="freeze UTC today as YYYY-MM-DD (tests / replay)",
    )
    demo.add_argument(
        "--all-open",
        action="store_true",
        help=(
            "include all open Kalshi tennis markets (disable UTC-today "
            "event-token filter on slate/map/snapshot/board/paper)"
        ),
    )
    demo.add_argument(
        "--csv",
        action="store_true",
        help="also write board CSV under data/boards/",
    )
    demo.add_argument(
        "--skip-slate",
        action="store_true",
        help="skip LiveTennis slate ingest (map/snapshot/board/paper only)",
    )
    demo.add_argument(
        "--list-unmapped",
        action="store_true",
        default=True,
        help="include unmapped yes_sub_title list (default: on)",
    )
    demo.add_argument(
        "--no-list-unmapped",
        action="store_false",
        dest="list_unmapped",
        help="omit unmapped yes_sub_title remediation list",
    )
    demo.add_argument(
        "--dry-run-steps",
        action="store_true",
        help="validate credentials + print planned steps only (no API calls)",
    )
    return parser


def require_credentials(settings: Settings) -> None:
    """Fail clearly when Kalshi or LiveTennis keys are missing."""
    missing: list[str] = []
    try:
        kalshi_key = settings.kalshi_api_key.get_secret_value().strip()
    except Exception:  # noqa: BLE001
        kalshi_key = ""
    if not kalshi_key:
        missing.append("kalshi_api_key")
    try:
        kalshi_pem = settings.kalshi_private_key.get_secret_value().strip()
    except Exception:  # noqa: BLE001
        kalshi_pem = ""
    if not kalshi_pem:
        missing.append("kalshi_private_key")
    lt = settings.livetennis_api_key
    lt_val = ""
    if lt is not None:
        try:
            lt_val = lt.get_secret_value().strip()
        except Exception:  # noqa: BLE001
            lt_val = ""
    if not lt_val:
        missing.append("LIVETENNIS_API_KEY / livetennis_api_key")
    if missing:
        raise MissingTennisCredentialsError(
            "missing required credentials for paper-demo: " + ", ".join(missing)
        )


def default_board_csv_path(today: date) -> Path:
    return Path("data") / "boards" / f"tennis_board_{today.isoformat()}.csv"


def summarize_counts(payload: dict[str, Any]) -> dict[str, Any]:
    """Flatten nested step payloads into a short counts block."""
    map_result = payload.get("map") or {}
    by_status = map_result.get("by_status") or {}
    board = payload.get("board") or {}
    paper = payload.get("paper") or {}
    snap = payload.get("snapshot") or {}
    slate = payload.get("slate") or {}
    return {
        "today": payload.get("today"),
        "today_rule": payload.get("today_rule"),
        "all_open": payload.get("all_open"),
        "markets": map_result.get("markets_discovered", snap.get("markets_discovered")),
        "open_total": map_result.get("open_total"),
        "today_filtered": map_result.get("today_filtered"),
        "mapped": by_status.get("mapped", 0),
        "unmapped": by_status.get("unmapped", 0),
        "ambiguous": by_status.get("ambiguous", 0),
        "snapshots_appended": snap.get("snapshots_appended"),
        "board_rows": board.get("rows"),
        "predictions_upserted": (
            board.get("scheduled_scored") if board.get("persisted") else 0
        ),
        "paper_positions": paper.get("positions"),
        "paper_fills_accepted": paper.get("fills_accepted"),
        "slate_matches": (
            slate["matches_upserted"]
            if "matches_upserted" in slate
            else slate.get("matches")
        ),
        "tennis_live_orders": False,
    }


def run_paper_demo(
    *,
    settings: Settings,
    today: date | None = None,
    write_csv: bool = False,
    skip_slate: bool = False,
    list_unmapped: bool = True,
    dry_run_steps: bool = False,
    all_open: bool = False,
) -> dict[str, Any]:
    """Execute the paper-demo chain; returns a JSON-serializable summary."""
    require_credentials(settings)
    day = today or datetime.now(timezone.utc).date()
    today_s = day.isoformat()
    all_open_flag = " --all-open" if all_open else ""
    steps = [
        (
            f"slate --allow-live{all_open_flag}"
            if not skip_slate
            else "(slate skipped)"
        ),
        f"markets map-active{all_open_flag}",
        f"markets snapshot-today{all_open_flag}",
        f"signals board --persist{all_open_flag}",
        f"signals paper --persist --report{all_open_flag}",
    ]
    payload: dict[str, Any] = {
        "command": "paper-demo",
        "today": today_s,
        "all_open": all_open,
        "today_rule": "all_open" if all_open else "utc_calendar_today",
        "tennis_live_orders": bool(settings.tennis_live_orders),
        "note": (
            "Paper-live demo only. Career Elo board vs Kalshi mid; "
            "calibration vs market > raw accuracy. Live orders stay off."
            + (
                " --all-open: UTC-today empty ≠ no tradeable markets."
                if all_open
                else ""
            )
        ),
        "steps": steps,
    }
    if dry_run_steps:
        payload["dry_run_steps"] = True
        payload["counts"] = summarize_counts(payload)
        return payload

    if settings.tennis_live_orders:
        # Defensive: demo must never imply live is on; still refuse if flipped.
        payload["warning"] = (
            "tennis_live_orders is true in settings — paper-demo does not "
            "place orders, but live flag should remain false for this milestone."
        )

    from supabase import create_client

    client = create_client(
        settings.supabase_url,
        settings.supabase_secret_key.get_secret_value(),
    )

    if not skip_slate:
        try:
            payload["slate"] = _run_ingestion_slate(
                settings, today=day, today_only=not all_open
            )
        except Exception as exc:
            payload["failed_step"] = "slate"
            payload["failed_error_type"] = type(exc).__name__
            raise

    from tennis.markets import cli as markets_cli
    from tennis.markets.unmapped import unique_unmapped_yes_sub_titles
    from tennis.signals import cli as signals_cli

    map_ns = argparse.Namespace(
        command="map-active",
        all_open=all_open,
        today=today_s,
        list_unmapped=list_unmapped,
    )
    try:
        map_result = markets_cli._dispatch(map_ns, settings)  # noqa: SLF001
    except Exception as exc:
        payload["failed_step"] = "map-active"
        payload["failed_error_type"] = type(exc).__name__
        raise
    payload["map"] = map_result

    snap_ns = argparse.Namespace(
        command="snapshot-today",
        all_open=all_open,
        today=today_s,
    )
    try:
        payload["snapshot"] = markets_cli._dispatch(snap_ns, settings)  # noqa: SLF001
    except Exception as exc:
        payload["failed_step"] = "snapshot-today"
        payload["failed_error_type"] = type(exc).__name__
        raise

    csv_path = str(default_board_csv_path(day)) if write_csv else None
    board_ns = argparse.Namespace(
        command="board",
        model_version=None,
        persist=True,
        csv=csv_path,
        no_table=False,
        today=today_s,
        all_open=all_open,
    )
    from tennis.signals.predict import DEFAULT_PAPER_MODEL_VERSION

    board_ns.model_version = DEFAULT_PAPER_MODEL_VERSION
    try:
        board_result = signals_cli._run_board(board_ns, settings, client)  # noqa: SLF001
    except Exception as exc:
        payload["failed_step"] = "board"
        payload["failed_error_type"] = type(exc).__name__
        raise
    board_result.pop("table", None)
    payload["board"] = board_result

    paper_ns = argparse.Namespace(
        command="paper",
        model_version=DEFAULT_PAPER_MODEL_VERSION,
        persist=True,
        report=True,
        all_open=all_open,
        today=today_s,
    )
    try:
        payload["paper"] = signals_cli._run_paper(paper_ns, settings, client)  # noqa: SLF001
    except Exception as exc:
        payload["failed_step"] = "paper"
        payload["failed_error_type"] = type(exc).__name__
        raise

    unmapped_rows = map_result.get("unmapped_details") or []
    if list_unmapped and unmapped_rows:
        payload["unmapped_yes_sub_titles"] = unique_unmapped_yes_sub_titles(
            unmapped_rows
        )
        payload["unmapped_details"] = unmapped_rows
    elif list_unmapped:
        payload["unmapped_yes_sub_titles"] = []
        payload["unmapped_details"] = []

    payload["counts"] = summarize_counts(payload)
    return payload


def _run_ingestion_slate(
    settings: Settings,
    *,
    today: date,
    today_only: bool = True,
) -> dict[str, Any]:
    """Run slate ingest for ``today``; return a compact summary dict."""
    from tennis.ingestion.slate import run_slate_from_settings

    summary = run_slate_from_settings(
        settings=settings,
        allow_live=True,
        today=today,
        today_only=today_only,
    )
    data = summary.model_dump()
    data["today"] = today.isoformat()
    data["today_only"] = today_only
    return data


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "paper-demo":
        print(f"unknown command {args.command}", file=sys.stderr)
        return 1
    try:
        settings = load_settings()
        today = date.fromisoformat(args.today) if args.today else None
        result = run_paper_demo(
            settings=settings,
            today=today,
            write_csv=bool(args.csv),
            skip_slate=bool(args.skip_slate),
            list_unmapped=bool(args.list_unmapped),
            dry_run_steps=bool(args.dry_run_steps),
            all_open=bool(args.all_open),
        )
    except MissingTennisCredentialsError as exc:
        print(f"tennis.ops paper-demo failed: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary; never echo secrets
        print(
            f"tennis.ops paper-demo failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1

    counts = result.get("counts") or {}
    open_total = counts.get("open_total")
    today_filtered = counts.get("today_filtered")
    scope = (
        f" open_total={open_total} today_filtered={today_filtered}"
        if open_total is not None or today_filtered is not None
        else ""
    )
    print(
        "paper-demo counts: "
        f"markets={counts.get('markets')} "
        f"mapped={counts.get('mapped')} "
        f"unmapped={counts.get('unmapped')} "
        f"board_rows={counts.get('board_rows')} "
        f"predictions_upserted={counts.get('predictions_upserted')}"
        f"{scope}"
        f" today_rule={counts.get('today_rule')}",
        file=sys.stderr,
    )
    unmapped_names = result.get("unmapped_yes_sub_titles") or []
    if unmapped_names:
        print(
            "unmapped yes_sub_title (alias remediation; do not guess IDs):",
            file=sys.stderr,
        )
        for name in unmapped_names:
            print(f"  - {name}", file=sys.stderr)

    print(json.dumps(result, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
