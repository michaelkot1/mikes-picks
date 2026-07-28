"""T9-2 shared board assembly tests."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from fake_supabase import FakeTennisSupabaseClient
from settings import Settings
from tennis.signals import board_data
from tennis.signals.board_data import assemble_board, clear_fitted_model_cache
from tennis.signals.cli import main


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


def _seed_board_fixture(client: FakeTennisSupabaseClient) -> None:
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
                "updated_at": f"2026-07-{10 + i}T20:00:00Z",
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
            "tournament_name": "ATP Washington",
            "winner_player_id": None,
            "is_retirement": False,
            "is_walkover": False,
            "updated_at": "2026-07-19T12:00:00Z",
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


def test_assemble_board_matches_cli_shape() -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    result = assemble_board(
        client=client,
        settings=_settings(),
        model_version="tennis-elo-career-v1",
        today=date(2026, 7, 19),
        today_only=True,
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
    )
    assert result.model_version == "tennis-elo-career-v1"
    assert result.rows
    assert result.tennis_live_orders is False
    assert result.live_orders is False
    row = result.rows[0]
    assert row.decision in ("BUY", "PASS")
    assert row.policy_phase == "pre_kickoff"
    assert row.status == "scheduled"
    assert row.tournament_name == "ATP Washington"
    assert row.surface == "hard"
    payload = result.to_payload()
    assert "board_computed_at" in payload
    assert (
        payload["buy_count"] + payload["pass_count"] + payload["watch_count"]
        == payload["rows"]
    )


def test_assemble_board_in_play_is_watch() -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    for row in client.tables["tennis_matches"]:
        if row["id"] == "match-today-board":
            row["status"] = "live"
            row["set_scores"] = [{"a": 6, "b": 4}]
    result = assemble_board(
        client=client,
        settings=_settings(),
        today=date(2026, 7, 19),
        now=datetime(2026, 7, 19, 20, 0, tzinfo=timezone.utc),
    )
    assert result.rows
    assert all(r.decision != "BUY" for r in result.rows)
    assert any(r.decision == "WATCH" for r in result.rows)
    assert any(r.set_scores for r in result.rows)


def test_assemble_board_finished_suppresses_buy() -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    for row in client.tables["tennis_matches"]:
        if row["id"] == "match-today-board":
            row["status"] = "finished"
            row["winner_player_id"] = "player-x"
    result = assemble_board(
        client=client,
        settings=_settings(),
        today=date(2026, 7, 19),
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
    )
    assert result.rows
    assert all(r.decision == "PASS" for r in result.rows)
    assert all(r.policy_phase == "finished" for r in result.rows)


def test_assemble_board_constant_model_version() -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    result = assemble_board(
        client=client,
        settings=_settings(),
        model_version="tennis-constant-v1",
        today=date(2026, 7, 19),
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
    )
    assert result.model_version == "tennis-constant-v1"
    assert result.rows
    assert result.rows[0].model_probability == 0.5


def test_cli_model_version_constant(capsys) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    code = main(
        [
            "board",
            "--today",
            "2026-07-19",
            "--model-version",
            "tennis-constant-v1",
            "--no-table",
        ],
        client=client,
        settings=_settings(),
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["model_version"] == "tennis-constant-v1"
    assert result["board"][0]["model_probability"] == 0.5


def test_settings_live_orders_untouched() -> None:
    settings = _settings()
    assert settings.tennis_live_orders is False


def test_assemble_board_reuses_fitted_model_cache(monkeypatch) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    clear_fitted_model_cache()
    calls: list[str] = []
    original = board_data.fit_registered_model

    def _counting_fit(version, *args, **kwargs):
        calls.append(version)
        return original(version, *args, **kwargs)

    monkeypatch.setattr(board_data, "fit_registered_model", _counting_fit)
    kwargs = dict(
        client=client,
        settings=_settings(),
        model_version="tennis-constant-v1",
        today=date(2026, 7, 19),
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
    )
    assemble_board(**kwargs)
    assemble_board(**kwargs)
    assert calls == ["tennis-constant-v1"]
    clear_fitted_model_cache()


def test_assemble_board_cache_invalidates_on_new_finished_match(monkeypatch) -> None:
    client = FakeTennisSupabaseClient()
    _seed_board_fixture(client)
    clear_fitted_model_cache()
    calls: list[str] = []
    original = board_data.fit_registered_model

    def _counting_fit(version, *args, **kwargs):
        calls.append(version)
        return original(version, *args, **kwargs)

    monkeypatch.setattr(board_data, "fit_registered_model", _counting_fit)
    kwargs = dict(
        client=client,
        settings=_settings(),
        model_version="tennis-constant-v1",
        today=date(2026, 7, 19),
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
    )
    assemble_board(**kwargs)
    client.tables["tennis_matches"].append(
        {
            "id": "finished-extra",
            "scheduled_start_at": "2026-07-18T18:00:00Z",
            "player_a_id": "player-x",
            "player_b_id": "player-y",
            "status": "finished",
            "season": 2026,
            "surface": "hard",
            "winner_player_id": "player-x",
            "is_retirement": False,
            "is_walkover": False,
            "updated_at": "2026-07-18T20:00:00Z",
        }
    )
    assemble_board(**kwargs)
    assert len(calls) == 2
    clear_fitted_model_cache()
