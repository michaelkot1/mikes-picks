"""Fetch → normalize → upsert orchestration for soccer history ingestion."""

from __future__ import annotations

import logging
from typing import Any

from ingestion.models import IngestSummary
from ingestion.providers.base import SoccerHistoryProvider
from ingestion.repository import MatchRepository
from settings import Settings, load_settings

logger = logging.getLogger(__name__)

# Settled after bzzoiro switch: MLS seasons with non-empty event data.
# Season metadata exists for older years, but /api/v2/events returns 0 rows
# before 2025 (verified 2026-07-17). 2026 includes scheduled/upcoming fixtures
# needed to map live Kalshi markets (M6). Revisit when 2019–2024 fill in.
DEFAULT_BACKFILL_SEASONS = [2025, 2026]


def parse_season_spec(spec: str) -> list[int]:
    """Parse ``2019`` or ``2019-2025`` into a sorted unique season list."""
    cleaned = spec.strip()
    if not cleaned:
        raise ValueError("season spec must be non-empty")
    if "-" in cleaned:
        start_s, end_s = cleaned.split("-", 1)
        start, end = int(start_s), int(end_s)
        if end < start:
            raise ValueError(f"invalid season range: {spec}")
        return list(range(start, end + 1))
    return [int(cleaned)]


def create_supabase_client(settings: Settings) -> Any:
    """Build a supabase-py client from settings (secret key only)."""
    from supabase import create_client

    return create_client(
        settings.supabase_url,
        settings.supabase_secret_key.get_secret_value(),
    )


def create_bzzoiro_provider(settings: Settings) -> SoccerHistoryProvider:
    from ingestion.providers.bzzoiro import BzzoiroProvider

    if settings.soccer_api_key is None:
        raise ValueError("soccer_api_key is required for live Bzzoiro Sports fetches")
    return BzzoiroProvider(settings.soccer_api_key.get_secret_value())


def run_ingest(
    *,
    seasons: list[int],
    provider: SoccerHistoryProvider,
    repository: MatchRepository,
    dry_run: bool = False,
) -> IngestSummary:
    """Fetch fixtures for seasons, then upsert teams/aliases/matches."""
    if not seasons:
        raise ValueError("at least one season is required")

    logger.info(
        "Starting ingest provider=%s seasons=%s dry_run=%s",
        provider.name,
        seasons,
        dry_run,
    )
    fixtures = provider.fetch_fixtures(seasons)
    counts = repository.upsert_matches(fixtures, dry_run=dry_run)
    summary = IngestSummary(
        seasons=list(seasons),
        fixtures_fetched=len(fixtures),
        matches_normalized=len(fixtures),
        teams_upserted=counts.teams,
        aliases_upserted=counts.aliases,
        matches_upserted=counts.matches,
        dry_run=dry_run,
        skipped_ambiguous_teams=counts.skipped_ambiguous_teams,
    )
    logger.info(
        "Ingest complete fixtures=%s matches_upserted=%s teams=%s aliases=%s "
        "skipped_ambiguous=%s dry_run=%s",
        summary.fixtures_fetched,
        summary.matches_upserted,
        summary.teams_upserted,
        summary.aliases_upserted,
        summary.skipped_ambiguous_teams,
        summary.dry_run,
    )
    return summary


def run_backfill_from_settings(
    *,
    season_spec: str | None = None,
    dry_run: bool = False,
    settings: Settings | None = None,
    provider: SoccerHistoryProvider | None = None,
    repository: MatchRepository | None = None,
) -> IngestSummary:
    """Convenience entry used by the CLI; clients may be injected for tests."""
    seasons = (
        parse_season_spec(season_spec)
        if season_spec is not None
        else list(DEFAULT_BACKFILL_SEASONS)
    )

    def _settings() -> Settings:
        return settings if settings is not None else load_settings()

    resolved_provider = (
        provider if provider is not None else create_bzzoiro_provider(_settings())
    )
    if repository is not None:
        resolved_repository = repository
    elif dry_run:
        # Dry-run never writes; avoid requiring live Supabase credentials.
        resolved_repository = MatchRepository(_DryRunClient())
    else:
        resolved_repository = MatchRepository(create_supabase_client(_settings()))
    return run_ingest(
        seasons=seasons,
        provider=resolved_provider,
        repository=resolved_repository,
        dry_run=dry_run,
    )


class _DryRunClient:
    """Placeholder client for dry-run upserts (no network I/O)."""

    def table(self, name: str) -> None:
        raise RuntimeError(f"dry-run client must not touch table={name}")
