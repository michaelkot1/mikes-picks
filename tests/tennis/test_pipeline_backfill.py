"""Pipeline dry-run / live-block tests (no live API, no live Supabase)."""

from __future__ import annotations

from datetime import date, datetime, timezone

from tennis.ingestion.models import NormalizedPlayer, NormalizedTennisMatch
from tennis.ingestion.pipeline import (
    iter_date_chunks,
    parse_season_spec,
    run_backfill_from_settings,
    run_ingest,
    season_date_window,
)
from tennis.ingestion.repository import TennisMatchRepository
from fake_supabase import FakeTennisSupabaseClient


class FixtureProvider:
    name = "api_tennis"

    def __init__(
        self,
        matches: list[NormalizedTennisMatch],
        *,
        once: bool = False,
    ) -> None:
        self._matches = matches
        self._once = once
        self._emitted = False
        self.fetch_calls: list[tuple[date, date]] = []

    def fetch_matches(
        self, *, date_start: date, date_stop: date
    ) -> list[NormalizedTennisMatch]:
        self.fetch_calls.append((date_start, date_stop))
        if self._once:
            if self._emitted:
                return []
            self._emitted = True
        return list(self._matches)

    def fetch_rankings(self, *, tour: str) -> list:
        return []


def _match() -> NormalizedTennisMatch:
    return NormalizedTennisMatch(
        source_provider="api_tennis",
        external_id="1",
        season=2024,
        scheduled_start_at=datetime(2024, 1, 2, 12, 0, tzinfo=timezone.utc),
        player_a=NormalizedPlayer(
            source_provider="api_tennis",
            external_player_id="a",
            name="A",
            tour="ATP",
        ),
        player_b=NormalizedPlayer(
            source_provider="api_tennis",
            external_player_id="b",
            name="B",
            tour="ATP",
        ),
        status="finished",
        tour="ATP",
        winner_side="A",
    )


def test_parse_season_spec_and_window() -> None:
    assert parse_season_spec("2024-2025") == [2024, 2025]
    assert season_date_window([2024, 2025]) == (date(2024, 1, 1), date(2025, 12, 31))


def test_iter_date_chunks() -> None:
    chunks = iter_date_chunks(date(2024, 1, 1), date(2024, 1, 10), chunk_days=7)
    assert chunks == [
        (date(2024, 1, 1), date(2024, 1, 7)),
        (date(2024, 1, 8), date(2024, 1, 10)),
    ]


def test_run_ingest_dry_run_idempotent_counts() -> None:
    provider = FixtureProvider([_match()])
    repo = TennisMatchRepository(FakeTennisSupabaseClient())
    summary = run_ingest(
        date_start=date(2024, 1, 1),
        date_stop=date(2024, 1, 7),
        provider=provider,
        repository=repo,
        dry_run=True,
    )
    assert summary.fixtures_fetched == 1
    assert summary.matches_upserted == 1
    assert summary.dry_run is True


def test_live_backfill_blocked_without_allow_live() -> None:
    summary = run_backfill_from_settings(
        season_spec="2024",
        dry_run=False,
        allow_live=False,
        provider=FixtureProvider([_match()]),
        repository=TennisMatchRepository(FakeTennisSupabaseClient()),
    )
    assert summary.live_blocked is True
    assert summary.matches_upserted == 0
    assert summary.note is not None


def test_allow_live_writes_via_injected_deps() -> None:
    client = FakeTennisSupabaseClient()
    summary = run_backfill_from_settings(
        season_spec="2024",
        dry_run=False,
        allow_live=True,
        provider=FixtureProvider([_match()], once=True),
        repository=TennisMatchRepository(client),
    )
    assert summary.live_blocked is False
    assert summary.matches_upserted == 1
    assert len(client.tables["tennis_matches"]) == 1
