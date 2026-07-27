"""Refresh helpers for the live odds display (T9-4).

Server-side only: re-pull Kalshi snapshots + optional slate status/scores,
then reassemble the board. Never exposes secrets to the browser.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from settings import Settings
from tennis.models.registry import default_model_version, list_model_versions
from tennis.signals.board_data import BoardAssemblyResult, assemble_board

DEFAULT_REFRESH_SECONDS = 20


@dataclass(frozen=True)
class RefreshResult:
    board: BoardAssemblyResult
    snapshot_summary: dict[str, Any] | None
    slate_summary: dict[str, Any] | None
    refreshed_at: datetime
    model_version: str
    compare_model_version: str | None
    compare_board: BoardAssemblyResult | None


def refresh_board(
    *,
    settings: Settings,
    client: Any,
    model_version: str | None = None,
    compare_model_version: str | None = None,
    today: date | None = None,
    today_only: bool = True,
    refresh_snapshots: bool = True,
    refresh_slate: bool = False,
    all_open: bool = False,
    now: datetime | None = None,
) -> RefreshResult:
    """Optionally refresh market data, then assemble one or two boards."""
    version = model_version or default_model_version()
    day = today or datetime.now(timezone.utc).date()
    today_only_flag = today_only and not all_open
    clock = now
    if clock is None and today is not None:
        clock = datetime(day.year, day.month, day.day, 12, 0, tzinfo=timezone.utc)

    snapshot_summary: dict[str, Any] | None = None
    slate_summary: dict[str, Any] | None = None

    if refresh_slate:
        slate_summary = _safe_slate_refresh(settings, day=day, today_only=today_only_flag)

    if refresh_snapshots:
        snapshot_summary = _safe_snapshot_refresh(
            settings, day=day, today_only=today_only_flag
        )

    board = assemble_board(
        client=client,
        settings=settings,
        model_version=version,
        today=day,
        today_only=today_only_flag,
        persist=False,
        now=clock,
    )
    compare_board: BoardAssemblyResult | None = None
    if compare_model_version and compare_model_version != version:
        compare_board = assemble_board(
            client=client,
            settings=settings,
            model_version=compare_model_version,
            today=day,
            today_only=today_only_flag,
            persist=False,
            now=clock,
        )

    return RefreshResult(
        board=board,
        snapshot_summary=snapshot_summary,
        slate_summary=slate_summary,
        refreshed_at=datetime.now(timezone.utc),
        model_version=version,
        compare_model_version=compare_model_version,
        compare_board=compare_board,
    )


def available_models() -> list[str]:
    return list_model_versions()


def _safe_snapshot_refresh(
    settings: Settings, *, day: date, today_only: bool
) -> dict[str, Any] | None:
    try:
        from tennis.markets import cli as markets_cli

        ns = argparse.Namespace(
            command="snapshot-today",
            today=day.isoformat(),
            all_open=not today_only,
        )
        return markets_cli._run_snapshot_today(ns, settings)  # noqa: SLF001
    except Exception as exc:  # noqa: BLE001 - display must stay up
        return {"error": type(exc).__name__, "ok": False}


def _safe_slate_refresh(
    settings: Settings, *, day: date, today_only: bool
) -> dict[str, Any] | None:
    try:
        from tennis.ops.cli import _run_ingestion_slate

        return _run_ingestion_slate(settings, today=day, today_only=today_only)
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__, "ok": False}
