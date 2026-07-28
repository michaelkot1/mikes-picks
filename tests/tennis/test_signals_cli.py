"""T5-3/T5-4/T6/T7 CLI smoke: report, board, edges, execute dry-run, today-only."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from settings import Settings
from tennis.signals.cli import LIVE_ORDERS_ENABLED, build_parser, main
from tennis.signals.models import Prediction
from tennis.signals.repository import TennisSignalRepository

from fake_supabase import FakeTennisSupabaseClient

UTC = timezone.utc
KICKOFF = datetime(2026, 7, 19, 19, 30, tzinfo=UTC)
T0 = datetime(2026, 7, 19, 12, 0, tzinfo=UTC)


def _settings(**overrides) -> Settings:
    base = dict(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="test-secret",
        kalshi_api_key="test-key",
        kalshi_private_key="test-private",
        tennis_live_orders=False,
        live_orders=False,
    )
    base.update(overrides)
    return Settings(**base)


def test_execute_subcommand_exists_live_disabled_by_default() -> None:
    parser = build_parser()
    choices = set()
    for action in parser._subparsers._group_actions:  # noqa: SLF001
        if getattr(action, "choices", None):
            choices.update(action.choices.keys())
    assert "execute" in choices
    assert "edges" in choices
    assert "paper" in choices
    assert "report" in choices
    assert "review" in choices
    assert "board" in choices
    assert LIVE_ORDERS_ENABLED is False
    args = parser.parse_args(["execute"])
    assert args.all_open is False


def test_review_subcommand_empty(capsys) -> None:
    client = FakeTennisSupabaseClient()
    code = main(["review", "--day", "2026-07-27"], client=client, settings=_settings())
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["command"] == "review"
    assert out["summary"]["n_scored"] == 0


def test_review_scores_finished_prediction(capsys) -> None:
    client = FakeTennisSupabaseClient()
    client.tables["tennis_predictions"].append(
        {
            "match_id": "match-1",
            "model_version": "tennis-elo-career-v1",
            "predicted_at": "2026-07-27T12:00:00Z",
            "kickoff_at": "2026-07-27T18:00:00Z",
            "p_player_a": 0.75,
            "p_player_b": 0.25,
        }
    )
    client.tables["tennis_matches"].append(
        {
            "id": "match-1",
            "status": "finished",
            "player_a_id": "pa",
            "player_b_id": "pb",
            "winner_player_id": "pa",
            "scheduled_start_at": "2026-07-27T18:00:00Z",
        }
    )
    code = main(
        ["review", "--day", "2026-07-27", "--include-rows"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["n_scored"] == 1
    assert out["summary"]["model_brier"] is not None
    assert len(out["rows"]) == 1
    assert out["rows"][0]["outcome_a"] == 1


def test_edges_defaults_today_only() -> None:
    parser = build_parser()
    args = parser.parse_args(["edges", "--model-version", "tennis-elo-career-v1"])
    assert args.all_open is False


def test_report_empty_ledger() -> None:
    client = FakeTennisSupabaseClient()
    code = main(["report"], client=client, settings=_settings())
    assert code == 0


def test_report_nonempty_after_paper_persist(capsys) -> None:
    client = FakeTennisSupabaseClient()
    # Seed a settled paper trade directly.
    client.tables["tennis_paper_trades"].append(
        {
            "trade_key": "t1",
            "match_id": "match-1",
            "market_ticker": "KXATPMATCH-26JUL19ABCD-A",
            "contract_outcome": "player_a",
            "model_version": "tennis-elo-career-v1",
            "side": "buy_yes",
            "contracts": 1,
            "entry_observed_at": "2026-07-19T15:00:00Z",
            "entry_price": "0.40",
            "entry_fee": "0.02",
            "entry_break_even": "0.42",
            "entry_model_probability": 0.7,
            "entry_conservative_edge": 0.26,
            "status": "settled",
            "settlement_outcome": "player_a",
            "realized_pnl": "0.58",
            "held_to_settlement_pnl": "0.58",
            "policy_payload": {},
        }
    )
    code = main(
        ["report", "--model-version", "tennis-elo-career-v1"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    assert '"empty": false' in out or '"empty":false' in out
    assert "0.58" in out


def test_edges_today_only_skips_other_days(capsys) -> None:
    client = FakeTennisSupabaseClient()
    repo = TennisSignalRepository(client)
    repo.upsert_prediction(
        Prediction(
            match_id="match-today",
            model_version="tennis-elo-career-v1",
            predicted_at=T0,
            kickoff_at=KICKOFF,
            p_player_a=0.6,
            p_player_b=0.4,
        )
    )
    client.tables["tennis_matches"].append(
        {
            "id": "match-today",
            "scheduled_start_at": "2026-07-19T19:30:00Z",
            "player_a_id": "a",
            "player_b_id": "b",
            "status": "scheduled",
            "season": 2026,
        }
    )
    client.tables["tennis_matches"].append(
        {
            "id": "match-other",
            "scheduled_start_at": "2026-07-20T19:30:00Z",
            "player_a_id": "c",
            "player_b_id": "d",
            "status": "scheduled",
            "season": 2026,
        }
    )
    client.tables["tennis_market_match_mappings"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL19ABCD-A",
            "mapping_status": "mapped",
            "match_id": "match-today",
            "contract_type": "match_winner",
            "contract_outcome": "player_a",
            "candidate_match_ids": [],
        }
    )
    client.tables["tennis_market_match_mappings"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL20WXYZ-A",
            "mapping_status": "mapped",
            "match_id": "match-other",
            "contract_type": "match_winner",
            "contract_outcome": "player_a",
            "candidate_match_ids": [],
        }
    )
    client.tables["tennis_market_snapshots"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL19ABCD-A",
            "match_id": "match-today",
            "period_start_at": "2026-07-19T15:00:00Z",
            "period_end_at": "2026-07-19T15:00:00Z",
            "observed_at": "2026-07-19T15:00:00Z",
            "interval_minutes": 0,
            "yes_ask": "0.50",
            "yes_bid": "0.48",
            "volume": "0",
            "open_interest": "0",
            "raw_payload": {},
            "source_provider": "kalshi",
        }
    )
    code = main(
        [
            "edges",
            "--model-version",
            "tennis-elo-career-v1",
            "--today",
            "2026-07-19",
        ],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    assert '"today_only": true' in out or '"today_only":true' in out
    assert '"live_orders": false' in out or '"live_orders":false' in out


# ── T6 board tests ──────────────────────────────────────────────────────


def _seed_board_fixture(client: FakeTennisSupabaseClient) -> None:
    """Seed finished history + scheduled today match + mapping + snapshot."""
    for i in range(5):
        client.tables["tennis_matches"].append(
            {
                "id": f"finished-{i}",
                "scheduled_start_at": f"2026-07-{10 + i}T18:00:00Z",
                "player_a_id": "player-x",
                "player_b_id": "player-y",
                "status": "finished",
                "season": 2026,
                "surface": "hard",
                "winner_player_id": "player-x" if i % 2 == 0 else "player-y",
                "is_retirement": False,
                "is_walkover": False,
            }
        )
    client.tables["tennis_matches"].append(
        {
            "id": "match-today-board",
            "scheduled_start_at": "2026-07-19T19:30:00Z",
            "player_a_id": "player-x",
            "player_b_id": "player-y",
            "status": "scheduled",
            "season": 2026,
            "surface": "hard",
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
        }
    )
    client.tables["tennis_player_aliases"].append(
        {"player_id": "player-x", "name": "Player X", "source_provider": "kalshi"}
    )
    client.tables["tennis_player_aliases"].append(
        {"player_id": "player-y", "name": "Player Y", "source_provider": "kalshi"}
    )
    client.tables["tennis_market_match_mappings"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL19ABCD-A",
            "mapping_status": "mapped",
            "match_id": "match-today-board",
            "contract_type": "match_winner",
            "contract_outcome": "player_a",
            "candidate_match_ids": [],
        }
    )
    client.tables["tennis_market_snapshots"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL19ABCD-A",
            "match_id": "match-today-board",
            "period_start_at": "2026-07-19T15:00:00Z",
            "period_end_at": "2026-07-19T15:00:00Z",
            "observed_at": "2026-07-19T15:00:00Z",
            "interval_minutes": 0,
            "yes_ask": "0.45",
            "yes_bid": "0.43",
            "volume": "0",
            "open_interest": "0",
            "raw_payload": {},
            "source_provider": "kalshi",
        }
    )


def test_board_subcommand_exists() -> None:
    parser = build_parser()
    choices = set()
    for action in parser._subparsers._group_actions:  # noqa: SLF001
        if getattr(action, "choices", None):
            choices.update(action.choices.keys())
    assert "board" in choices


def test_board_empty_slate(capsys) -> None:
    client = FakeTennisSupabaseClient()
    code = main(
        ["board", "--today", "2026-07-19", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    assert result["command"] == "board"
    assert result["rows"] == 0
    assert result["live_orders"] is False
    assert result["today_only"] is True


def test_board_renders_buy_or_pass(capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    code = main(
        ["board", "--today", "2026-07-19", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    assert result["command"] == "board"
    assert result["today_only"] is True
    assert result["live_orders"] is False
    assert result["rows"] >= 1
    row = result["board"][0]
    assert row["decision"] in ("BUY", "PASS")
    assert row["match_id"] == "match-today-board"
    assert row["player_a"] == "Player X"
    assert row["player_b"] == "Player Y"
    assert row["model_probability"] is not None
    assert row["break_even"] is not None
    assert row["edge"] is not None
    assert isinstance(row["reason"], str)


def test_board_persist_upserts_predictions(capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    code = main(
        ["board", "--today", "2026-07-19", "--persist", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    assert len(client.tables["tennis_predictions"]) >= 1


def test_board_no_mapped_market_shows_pass(capsys) -> None:
    client = FakeTennisSupabaseClient()
    for i in range(3):
        client.tables["tennis_matches"].append(
            {
                "id": f"fin-{i}",
                "scheduled_start_at": f"2026-07-{10 + i}T18:00:00Z",
                "player_a_id": "pa",
                "player_b_id": "pb",
                "status": "finished",
                "season": 2026,
                "winner_player_id": "pa",
                "is_retirement": False,
                "is_walkover": False,
            }
        )
    client.tables["tennis_matches"].append(
        {
            "id": "unmapped-today",
            "scheduled_start_at": "2026-07-19T20:00:00Z",
            "player_a_id": "pa",
            "player_b_id": "pb",
            "status": "scheduled",
            "season": 2026,
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
        }
    )
    code = main(
        ["board", "--today", "2026-07-19", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    for row in result["board"]:
        if row["match_id"] == "unmapped-today":
            assert row["decision"] == "PASS"
            assert row["reason"] == "no_mapped_market"


def test_board_no_snapshot_shows_pass(capsys) -> None:
    client = FakeTennisSupabaseClient()
    for i in range(3):
        client.tables["tennis_matches"].append(
            {
                "id": f"fin-{i}",
                "scheduled_start_at": f"2026-07-{10 + i}T18:00:00Z",
                "player_a_id": "pa",
                "player_b_id": "pb",
                "status": "finished",
                "season": 2026,
                "winner_player_id": "pa",
                "is_retirement": False,
                "is_walkover": False,
            }
        )
    client.tables["tennis_matches"].append(
        {
            "id": "mapped-no-snap",
            "scheduled_start_at": "2026-07-19T20:00:00Z",
            "player_a_id": "pa",
            "player_b_id": "pb",
            "status": "scheduled",
            "season": 2026,
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
        }
    )
    client.tables["tennis_market_match_mappings"].append(
        {
            "market_ticker": "KXATPMATCH-NOSNAP-A",
            "mapping_status": "mapped",
            "match_id": "mapped-no-snap",
            "contract_type": "match_winner",
            "contract_outcome": "player_a",
            "candidate_match_ids": [],
        }
    )
    code = main(
        ["board", "--today", "2026-07-19", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    for row in result["board"]:
        if row["match_id"] == "mapped-no-snap":
            assert row["decision"] == "PASS"
            assert row["reason"] == "no_prekickoff_snapshot"


def test_board_csv_output(capsys, tmp_path) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    csv_file = str(tmp_path / "board.csv")
    code = main(
        ["board", "--today", "2026-07-19", "--csv", csv_file, "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    assert "csv" in result
    import csv as csv_mod
    from pathlib import Path

    with Path(csv_file).open() as f:
        reader = csv_mod.DictReader(f)
        rows = list(reader)
    assert len(rows) >= 1
    assert rows[0]["player_a"] == "Player X"


def test_board_table_on_stderr(capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    code = main(
        ["board", "--today", "2026-07-19"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    captured = capsys.readouterr()
    assert "Player X" in captured.err or "player-x" in captured.err
    result = json.loads(captured.out)
    assert "table" not in result


def test_board_only_scores_today_not_other_days(capsys) -> None:
    """Board rows should only include matches on the given --today date."""
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    client.tables["tennis_matches"].append(
        {
            "id": "match-tomorrow",
            "scheduled_start_at": "2026-07-21T20:00:00Z",
            "player_a_id": "player-x",
            "player_b_id": "player-y",
            "status": "scheduled",
            "season": 2026,
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
        }
    )
    code = main(
        ["board", "--today", "2026-07-19", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    board_match_ids = {row["match_id"] for row in result["board"]}
    assert "match-tomorrow" not in board_match_ids


def test_board_model_fit_uses_finished_only(capsys) -> None:
    """Confirm finished_train count in board output."""
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    code = main(
        ["board", "--today", "2026-07-19", "--no-table"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    assert result["finished_train"] == 5


# ── T7 execute tests ────────────────────────────────────────────────────


def _seed_execute_fixture(client: FakeTennisSupabaseClient) -> None:
    """Mapped today match + prediction + snapshot for dry-run execute."""
    client.tables["tennis_matches"].append(
        {
            "id": "match-today-exec",
            "scheduled_start_at": "2026-07-19T19:30:00Z",
            "player_a_id": "player-x",
            "player_b_id": "player-y",
            "status": "scheduled",
            "season": 2026,
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
        }
    )
    client.tables["tennis_matches"].append(
        {
            "id": "match-tomorrow-exec",
            "scheduled_start_at": "2026-07-20T19:30:00Z",
            "player_a_id": "player-x",
            "player_b_id": "player-y",
            "status": "scheduled",
            "season": 2026,
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
        }
    )
    repo = TennisSignalRepository(client)
    repo.upsert_prediction(
        Prediction(
            match_id="match-today-exec",
            model_version="tennis-elo-career-v1",
            predicted_at=T0,
            kickoff_at=KICKOFF,
            p_player_a=0.70,
            p_player_b=0.30,
        )
    )
    repo.upsert_prediction(
        Prediction(
            match_id="match-tomorrow-exec",
            model_version="tennis-elo-career-v1",
            predicted_at=datetime(2026, 7, 20, 12, 0, tzinfo=UTC),
            kickoff_at=datetime(2026, 7, 20, 19, 30, tzinfo=UTC),
            p_player_a=0.70,
            p_player_b=0.30,
        )
    )
    client.tables["tennis_market_match_mappings"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL19EXEC-A",
            "mapping_status": "mapped",
            "match_id": "match-today-exec",
            "contract_type": "match_winner",
            "contract_outcome": "player_a",
            "candidate_match_ids": [],
        }
    )
    client.tables["tennis_market_match_mappings"].append(
        {
            "market_ticker": "KXATPMATCH-26JUL20EXEC-A",
            "mapping_status": "mapped",
            "match_id": "match-tomorrow-exec",
            "contract_type": "match_winner",
            "contract_outcome": "player_a",
            "candidate_match_ids": [],
        }
    )
    for ticker, match_id, observed in (
        ("KXATPMATCH-26JUL19EXEC-A", "match-today-exec", "2026-07-19T15:00:00Z"),
        ("KXATPMATCH-26JUL20EXEC-A", "match-tomorrow-exec", "2026-07-20T15:00:00Z"),
    ):
        client.tables["tennis_market_snapshots"].append(
            {
                "market_ticker": ticker,
                "match_id": match_id,
                "period_start_at": observed,
                "period_end_at": observed,
                "interval_minutes": 0,
                "yes_ask": "0.40",
                "yes_bid": "0.38",
                "volume": "0",
                "open_interest": "0",
                "raw_payload": {},
                "source_provider": "kalshi",
            }
        )


def test_execute_dry_run_never_calls_create_order(capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_execute_fixture(client)
    calls: list[dict] = []

    class FakeKalshi:
        def create_order(self, body: dict) -> dict:
            calls.append(body)
            return {"order_id": "should-not-happen"}

    code = main(
        ["execute", "--today", "2026-07-19"],
        client=client,
        settings=_settings(tennis_live_orders=False, live_orders=True),
        kalshi_client=FakeKalshi(),
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["command"] == "execute"
    assert result["mode"] == "dry_run"
    assert result["tennis_live_orders"] is False
    assert result["live_orders"] is False
    assert result["today_only"] is True
    assert result["today_rule"] == "exact_utc_today"
    assert result["submitted"] == 0
    assert result["buy_signals"] >= 1
    assert len(result["orders"]) == result["buy_signals"]
    assert result["orders"][0]["ticker"] == "KXATPMATCH-26JUL19EXEC-A"
    assert "kalshi_body" in result["orders"][0]
    assert calls == []


def test_execute_exact_utc_today_excludes_today_plus_one(capsys) -> None:
    """today∪today+1 is in load_matches; execute keeps exact UTC today only."""
    client = FakeTennisSupabaseClient()
    _seed_execute_fixture(client)
    code = main(
        ["execute", "--today", "2026-07-19"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    tickers = {o["ticker"] for o in result["orders"]}
    assert "KXATPMATCH-26JUL19EXEC-A" in tickers
    assert "KXATPMATCH-26JUL20EXEC-A" not in tickers


def test_execute_empty_predictions(capsys) -> None:
    client = FakeTennisSupabaseClient()
    code = main(
        ["execute", "--today", "2026-07-19"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "empty"
    assert result["mode"] == "dry_run"
    assert result["orders"] == []
    assert result["tennis_live_orders"] is False


def _seed_set_score_fixture(client: FakeTennisSupabaseClient) -> None:
    """History before the target day plus one scheduled match on the day."""
    straight = [{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 3}]
    decider = [
        {"set": 1, "a": 6, "b": 4},
        {"set": 2, "a": 3, "b": 6},
        {"set": 3, "a": 4, "b": 6},
    ]
    for index in range(30):
        day = 1 + index % 27
        client.tables["tennis_matches"].append(
            {
                "id": f"hist-{index:02d}",
                "season": 2026,
                "scheduled_start_at": f"2026-07-{day:02d}T10:00:00Z",
                "player_a_id": "pa",
                "player_b_id": "pb",
                "status": "completed",
                "set_scores": decider if index % 3 == 0 else straight,
                "winner_player_id": "pb" if index % 3 == 0 else "pa",
                "best_of": 3,
            }
        )
    client.tables["tennis_matches"].append(
        {
            "id": "today-1",
            "season": 2026,
            "scheduled_start_at": "2026-07-28T15:00:00Z",
            "player_a_id": "pa",
            "player_b_id": "pb",
            "status": "scheduled",
            "best_of": 3,
        }
    )
    # A second slate match with a player who has no history → must skip.
    client.tables["tennis_matches"].append(
        {
            "id": "today-2",
            "season": 2026,
            "scheduled_start_at": "2026-07-28T17:00:00Z",
            "player_a_id": "pa",
            "player_b_id": "unknown",
            "status": "scheduled",
            "best_of": 3,
        }
    )
    client.tables["tennis_player_aliases"].extend(
        [
            {"player_id": "pa", "name": "Player A"},
            {"player_id": "pb", "name": "Player B"},
        ]
    )


def test_set_score_subcommand_predicts_slate(capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_set_score_fixture(client)
    code = main(
        ["set-score", "--today", "2026-07-28", "--include-skips"],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["command"] == "set-score"
    assert result["model_version"] == "tennis-setscore-elo-v1"
    assert result["today"] == "2026-07-28"
    assert result["slate_matches"] == 2
    assert result["predicted"] == 1
    assert result["skipped"] == 1
    assert result["skipped_by_reason"] == {"insufficient_history": 1}
    assert result["persisted"] is False
    assert result["live_orders"] is False

    row = result["predictions"][0]
    assert row["match_id"] == "today-1"
    assert row["player_a"] == "Player A"
    assert row["most_likely_scoreline"] in {"2-0", "2-1", "1-2", "0-2"}
    assert sum(row[key] for key in ("p_2_0", "p_2_1", "p_1_2", "p_0_2")) == pytest.approx(
        1.0, abs=1e-3
    )
    assert result["skips"][0]["match_id"] == "today-2"


def test_set_score_history_excludes_the_target_day(capsys) -> None:
    """Same-day results must never enter the fit (no leakage)."""
    client = FakeTennisSupabaseClient()
    _seed_set_score_fixture(client)
    client.tables["tennis_matches"].append(
        {
            "id": "today-finished",
            "season": 2026,
            "scheduled_start_at": "2026-07-28T09:00:00Z",
            "player_a_id": "pa",
            "player_b_id": "pb",
            "status": "completed",
            "set_scores": [{"set": 1, "a": 6, "b": 0}, {"set": 2, "a": 6, "b": 0}],
            "winner_player_id": "pa",
            "best_of": 3,
        }
    )
    code = main(
        ["set-score", "--today", "2026-07-28"], client=client, settings=_settings()
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["history_matches"] == 30
    assert result["slate_matches"] == 3


def test_set_score_writes_csv(tmp_path, capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_set_score_fixture(client)
    target = tmp_path / "boards" / "set_score.csv"
    code = main(
        ["set-score", "--today", "2026-07-28", "--csv", str(target)],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    assert json.loads(capsys.readouterr().out)["csv"] == str(target)
    assert "most_likely_scoreline" in target.read_text(encoding="utf-8")
