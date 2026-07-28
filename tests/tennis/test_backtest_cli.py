"""T9-F11 ``python -m tennis.backtest`` CLI with an injected fake client."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fake_supabase import FakeTennisSupabaseClient

from tennis.backtest.cli import main

UTC = timezone.utc

_STRAIGHT_A = [{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 3}]
_DECIDER_B = [
    {"set": 1, "a": 6, "b": 4},
    {"set": 2, "a": 3, "b": 6},
    {"set": 3, "a": 4, "b": 6},
]


def _client_with_history(count: int = 60) -> FakeTennisSupabaseClient:
    client = FakeTennisSupabaseClient()
    base = datetime(2026, 5, 1, 12, tzinfo=UTC)
    for index in range(count):
        decider = index % 3 == 0
        client.tables["tennis_matches"].append(
            {
                "id": f"m{index:03d}",
                "season": 2026,
                "scheduled_start_at": (base + timedelta(days=index)).isoformat(),
                "player_a_id": "A",
                "player_b_id": "B",
                "status": "completed",
                "surface": "hard",
                "set_scores": _DECIDER_B if decider else _STRAIGHT_A,
                "winner_player_id": "B" if decider else "A",
                "is_retirement": False,
                "is_walkover": False,
                "best_of": 3,
            }
        )
    return client


def test_set_score_run_prints_metrics(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        ["set-score", "--folds", "3", "--min-train-matches", "10"],
        client=_client_with_history(),
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "set-score"
    assert payload["model_version"] == "tennis-setscore-elo-v1"
    assert payload["persisted"] is False
    assert payload["aggregate"]["matches"] > 0
    assert payload["finished_matches_loaded"] == 60
    # Nothing may be written to the binary backtest runs table.


def test_set_score_does_not_write_supabase() -> None:
    client = _client_with_history()
    assert main(
        ["set-score", "--folds", "3", "--min-train-matches", "10"], client=client
    ) == 0
    assert client.tables["tennis_backtest_runs"] == []


def test_json_out_writes_records(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "boards" / "set_score.json"
    exit_code = main(
        [
            "set-score",
            "--folds",
            "3",
            "--min-train-matches",
            "10",
            "--json-out",
            str(target),
        ],
        client=_client_with_history(),
    )
    assert exit_code == 0
    assert json.loads(capsys.readouterr().out)["json_out"] == str(target)
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["records"]


def test_unknown_model_version_fails_cleanly(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        ["set-score", "--model-version", "not-a-model"],
        client=_client_with_history(),
    )
    assert exit_code == 1
    assert "tennis.backtest set-score failed" in capsys.readouterr().err


def test_too_little_history_fails_cleanly(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(["set-score"], client=_client_with_history(count=2))
    assert exit_code == 1
    assert "no usable folds" in capsys.readouterr().err
