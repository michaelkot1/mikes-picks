"""Pipeline and CLI tests: season parsing, dry-run, end-to-end with fakes."""

from __future__ import annotations

import json

import pytest

from ingestion.cli import build_parser, main
from ingestion.models import NormalizedMatch
from ingestion.pipeline import (
    DEFAULT_BACKFILL_SEASONS,
    parse_season_spec,
    run_backfill_from_settings,
    run_ingest,
)
from ingestion.repository import MatchRepository
from settings import Settings

from fake_supabase import FakeSupabaseClient
from test_repository import make_match, make_team


class FakeProvider:
    name = "bzzoiro"

    def __init__(self, matches: list[NormalizedMatch]) -> None:
        self._matches = matches
        self.requested_seasons: list[list[int]] = []

    def fetch_fixtures(self, seasons: list[int]) -> list[NormalizedMatch]:
        self.requested_seasons.append(list(seasons))
        return [m for m in self._matches if m.season in seasons]


def _sample_matches() -> list[NormalizedMatch]:
    galaxy = make_team("1602", "LA Galaxy")
    miami = make_team("1616", "Inter Miami")
    sounders = make_team("1595", "Seattle Sounders")
    return [
        make_match("f1", home=galaxy, away=miami, season=2024),
        make_match("f2", home=sounders, away=galaxy, season=2024),
        make_match("f3", home=miami, away=sounders, season=2025),
    ]


def test_parse_season_spec_single_and_range() -> None:
    assert parse_season_spec("2024") == [2024]
    assert parse_season_spec("2019-2025") == [2019, 2020, 2021, 2022, 2023, 2024, 2025]
    with pytest.raises(ValueError):
        parse_season_spec("2025-2019")
    with pytest.raises(ValueError):
        parse_season_spec("  ")


def test_default_backfill_seasons_is_provider_available() -> None:
    assert DEFAULT_BACKFILL_SEASONS == [2025, 2026]
    assert len(DEFAULT_BACKFILL_SEASONS) == 2


def test_run_ingest_end_to_end_with_fakes() -> None:
    provider = FakeProvider(_sample_matches())
    client = FakeSupabaseClient()
    summary = run_ingest(
        seasons=[2024, 2025],
        provider=provider,
        repository=MatchRepository(client),
    )

    assert provider.requested_seasons == [[2024, 2025]]
    assert summary.fixtures_fetched == 3
    assert summary.matches_upserted == 3
    assert summary.teams_upserted == 3
    assert summary.dry_run is False
    assert len(client.tables["matches"]) == 3


def test_run_ingest_rerun_zero_duplicates() -> None:
    provider = FakeProvider(_sample_matches())
    client = FakeSupabaseClient()
    run_ingest(seasons=[2024, 2025], provider=provider, repository=MatchRepository(client))
    summary = run_ingest(
        seasons=[2024, 2025], provider=provider, repository=MatchRepository(client)
    )

    assert summary.matches_upserted == 3
    assert len(client.tables["matches"]) == 3
    assert len(client.tables["teams"]) == 3
    assert len(client.tables["team_aliases"]) == 3


def test_run_ingest_requires_seasons() -> None:
    with pytest.raises(ValueError, match="at least one season"):
        run_ingest(
            seasons=[],
            provider=FakeProvider([]),
            repository=MatchRepository(FakeSupabaseClient()),
        )


def test_backfill_dry_run_needs_no_supabase_client(tmp_path) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text(
        "supabase_url=https://example.supabase.co\n"
        "supabase_secret_key=fake-supabase-secret\n"
        "kalshi_api_key=fake-kalshi-key\n"
        "kalshi_private_key=fake-kalshi-private\n"
        "soccer_api_key=fake-soccer-key\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    provider = FakeProvider(_sample_matches())

    summary = run_backfill_from_settings(
        season_spec="2024-2025",
        dry_run=True,
        settings=settings,
        provider=provider,
    )

    assert summary.dry_run is True
    assert summary.seasons == [2024, 2025]
    assert summary.fixtures_fetched == 3
    assert summary.matches_upserted == 3


def test_cli_default_seasons_and_dry_run_flag() -> None:
    parser = build_parser()
    args = parser.parse_args(["backfill", "--dry-run"])
    assert args.command == "backfill"
    assert args.seasons == "2025-2026"
    assert args.dry_run is True


def test_cli_backfill_dry_run_prints_summary(monkeypatch, capsys) -> None:
    from ingestion.models import IngestSummary

    captured_kwargs = {}

    def fake_backfill(**kwargs):
        captured_kwargs.update(kwargs)
        return IngestSummary(
            seasons=[2024],
            fixtures_fetched=3,
            matches_normalized=3,
            matches_upserted=3,
            dry_run=True,
        )

    monkeypatch.setattr("ingestion.cli.run_backfill_from_settings", fake_backfill)
    exit_code = main(["backfill", "--seasons", "2024", "--dry-run"])

    assert exit_code == 0
    assert captured_kwargs == {"season_spec": "2024", "dry_run": True}
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["dry_run"] is True
    assert payload["matches_upserted"] == 3


def test_cli_backfill_failure_returns_nonzero(monkeypatch, capsys, caplog) -> None:
    def fake_backfill(**kwargs):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr("ingestion.cli.run_backfill_from_settings", fake_backfill)
    exit_code = main(["backfill", "--dry-run"])
    assert exit_code == 1
    assert "RuntimeError" in caplog.text
    assert "provider unavailable" not in caplog.text


def test_cli_validation_error_does_not_log_secret_values(
    monkeypatch, caplog, tmp_path
) -> None:
    from pydantic import ValidationError

    def fake_backfill(**kwargs):
        # Simulate a settings ValidationError whose message embeds secret text.
        raise ValidationError.from_exception_data(
            "Settings",
            [
                {
                    "type": "missing",
                    "loc": ("supabase_url",),
                    "input": {
                        "supabase_secret_key": "LEAKED_SECRET_VALUE_SHOULD_NOT_APPEAR",
                    },
                }
            ],
        )

    monkeypatch.setattr("ingestion.cli.run_backfill_from_settings", fake_backfill)
    with caplog.at_level("ERROR"):
        exit_code = main(["backfill", "--dry-run"])
    assert exit_code == 1
    assert "LEAKED_SECRET_VALUE_SHOULD_NOT_APPEAR" not in caplog.text
    assert "ValidationError" in caplog.text
