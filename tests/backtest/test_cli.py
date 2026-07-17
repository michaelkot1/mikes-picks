"""Offline CLI smoke test: injected fake client, no settings or network."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from fake_supabase import FakeSupabaseClient

from backtest.cli import main

UTC = timezone.utc

SCORES = [(2, 0), (1, 1), (0, 1)]


def seed_matches(client: FakeSupabaseClient, count: int) -> None:
    teams = ["A", "B", "C", "D", "E", "F"]
    for index in range(count):
        kickoff = datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=index)
        home = teams[index % 6]
        away = teams[(index + 1) % 6]
        score = SCORES[index % 3]
        client.tables["matches"].append(
            {
                "id": f"m{index:03d}",
                "season": 2025,
                "kickoff_at": kickoff.isoformat().replace("+00:00", "Z"),
                "home_team_id": home,
                "away_team_id": away,
                "status": "FT",
                "home_score": score[0],
                "away_score": score[1],
            }
        )


def test_run_command_scores_all_rungs_offline_and_persists_runs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = FakeSupabaseClient()
    seed_matches(client, 66)

    exit_code = main(
        [
            "run",
            "--folds",
            "2",
            "--min-train-matches",
            "5",
            "--run-key-prefix",
            "cli-test",
        ],
        client=client,
    )

    assert exit_code == 0
    summary = json.loads(capsys.readouterr().out)
    run_keys = {run["run_key"] for run in summary["runs"]}
    assert {
        "cli-test-naive",
        "cli-test-elo",
        "cli-test-poisson",
        "cli-test-calibrated",
    } == run_keys
    assert summary["market_implied_baseline"]["status"] == "skipped"
    persisted = {row["run_key"] for row in client.tables["backtest_runs"]}
    assert persisted == run_keys
    for run in summary["runs"]:
        assert run["log_loss"] > 0.0
        assert 0.0 <= run["brier"] <= 2.0


def test_run_command_fails_cleanly_without_matches(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        ["run", "--run-key-prefix", "empty"],
        client=FakeSupabaseClient(),
    )

    assert exit_code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Backtest failed" in captured.err
