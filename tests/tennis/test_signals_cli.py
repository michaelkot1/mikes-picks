"""T5-3 / T5-4 CLI smoke: report empty/non-empty, no execute, today-only default."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from settings import Settings
from tennis.signals.cli import LIVE_ORDERS_ENABLED, build_parser, main
from tennis.signals.models import Prediction
from tennis.signals.repository import TennisSignalRepository

from fake_supabase import FakeTennisSupabaseClient

UTC = timezone.utc
KICKOFF = datetime(2026, 7, 19, 19, 30, tzinfo=UTC)
T0 = datetime(2026, 7, 19, 12, 0, tzinfo=UTC)


def _settings() -> Settings:
    return Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="test-secret",
        kalshi_api_key="test-key",
        kalshi_private_key="test-private",
    )


def test_no_execute_subcommand_and_live_disabled() -> None:
    parser = build_parser()
    choices = set()
    for action in parser._subparsers._group_actions:  # noqa: SLF001
        if getattr(action, "choices", None):
            choices.update(action.choices.keys())
    assert "execute" not in choices
    assert "edges" in choices
    assert "paper" in choices
    assert "report" in choices
    assert LIVE_ORDERS_ENABLED is False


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
