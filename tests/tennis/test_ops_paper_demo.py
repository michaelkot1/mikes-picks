"""Tests for T8-2 paper-demo ops wrapper helpers."""

from __future__ import annotations

import pytest

from settings import Settings
from tennis.ops.cli import (
    MissingTennisCredentialsError,
    build_parser,
    default_board_csv_path,
    require_credentials,
    run_paper_demo,
    summarize_counts,
)


def _settings(**overrides) -> Settings:
    base = dict(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="test-secret",
        kalshi_api_key="test-key",
        kalshi_private_key="test-private",
        livetennis_api_key="lt-test",
        tennis_live_orders=False,
    )
    base.update(overrides)
    return Settings(**base)


def test_paper_demo_parser() -> None:
    parser = build_parser()
    args = parser.parse_args(["paper-demo", "--csv", "--today", "2026-07-27"])
    assert args.command == "paper-demo"
    assert args.csv is True
    assert args.today == "2026-07-27"
    assert args.list_unmapped is True
    assert args.all_open is False


def test_paper_demo_parser_all_open() -> None:
    parser = build_parser()
    args = parser.parse_args(["paper-demo", "--all-open", "--csv"])
    assert args.command == "paper-demo"
    assert args.all_open is True
    assert args.csv is True


def test_require_credentials_missing_livetennis() -> None:
    settings = _settings(livetennis_api_key=None)
    with pytest.raises(MissingTennisCredentialsError) as exc:
        require_credentials(settings)
    assert "LIVETENNIS" in str(exc.value)


def test_require_credentials_ok() -> None:
    require_credentials(_settings())


def test_summarize_counts() -> None:
    counts = summarize_counts(
        {
            "today": "2026-07-27",
            "today_rule": "all_open",
            "all_open": True,
            "map": {
                "markets_discovered": 10,
                "open_total": 90,
                "today_filtered": 0,
                "by_status": {"mapped": 6, "unmapped": 3, "ambiguous": 1},
            },
            "snapshot": {"snapshots_appended": 6},
            "board": {"rows": 4, "persisted": True, "scheduled_scored": 2},
            "paper": {"positions": 1, "fills_accepted": 1},
            "slate": {"matches_upserted": 5},
        }
    )
    assert counts["markets"] == 10
    assert counts["open_total"] == 90
    assert counts["today_filtered"] == 0
    assert counts["mapped"] == 6
    assert counts["unmapped"] == 3
    assert counts["board_rows"] == 4
    assert counts["predictions_upserted"] == 2
    assert counts["all_open"] is True
    assert counts["today_rule"] == "all_open"
    assert counts["tennis_live_orders"] is False


def test_default_board_csv_path() -> None:
    from datetime import date

    path = default_board_csv_path(date(2026, 7, 27))
    assert str(path) == "data/boards/tennis_board_2026-07-27.csv"


def test_dry_run_steps_no_api() -> None:
    result = run_paper_demo(
        settings=_settings(),
        today=__import__("datetime").date(2026, 7, 27),
        dry_run_steps=True,
    )
    assert result["command"] == "paper-demo"
    assert result["dry_run_steps"] is True
    assert "slate" in " ".join(result["steps"][0]) or result["steps"]
    assert result["tennis_live_orders"] is False
    assert result["all_open"] is False
    assert result["today_rule"] == "utc_calendar_today"


def test_dry_run_steps_all_open() -> None:
    result = run_paper_demo(
        settings=_settings(),
        today=__import__("datetime").date(2026, 7, 27),
        dry_run_steps=True,
        all_open=True,
    )
    assert result["all_open"] is True
    assert result["today_rule"] == "all_open"
    assert any("--all-open" in step for step in result["steps"])
    assert result["tennis_live_orders"] is False
