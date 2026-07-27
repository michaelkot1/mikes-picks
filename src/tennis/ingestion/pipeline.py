"""Fetch → normalize → upsert orchestration for tennis history ingestion."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from settings import Settings, load_settings
from tennis.ingestion.models import TennisIngestSummary
from tennis.ingestion.providers.base import TennisHistoryProvider
from tennis.ingestion.repository import TennisMatchRepository

logger = logging.getLogger(__name__)

# LiveTennisAPI history docs: 2026 season onward (feed from late April 2026).
DEFAULT_BACKFILL_SEASONS = [2026]

LIVE_BACKFILL_BLOCK_REASON = (
    "Live tennis backfill is blocked until LiveTennisAPI smoke/coverage clears "
    "(set LIVETENNIS_API_KEY; see docs/tennis/m1_livetennisapi_notes.md). "
    "Use --dry-run with an injected provider in tests, or pass --allow-live "
    "after a valid Basic-plan key smoke passes."
)


def parse_season_spec(spec: str) -> list[int]:
    """Parse ``2024`` or ``2024-2025`` into a sorted unique season list."""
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


def season_date_window(seasons: list[int]) -> tuple[date, date]:
    """Inclusive calendar window covering the requested season years."""
    if not seasons:
        raise ValueError("at least one season is required")
    return date(min(seasons), 1, 1), date(max(seasons), 12, 31)


def iter_date_chunks(
    date_start: date,
    date_stop: date,
    *,
    chunk_days: int = 7,
) -> list[tuple[date, date]]:
    """Split a date range into inclusive chunks (API-friendly windows)."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be >= 1")
    if date_stop < date_start:
        raise ValueError("date_stop must be >= date_start")
    chunks: list[tuple[date, date]] = []
    cursor = date_start
    delta = timedelta(days=chunk_days - 1)
    while cursor <= date_stop:
        end = min(cursor + delta, date_stop)
        chunks.append((cursor, end))
        cursor = end + timedelta(days=1)
    return chunks


def create_supabase_client(settings: Settings) -> Any:
    """Build a supabase-py client from settings (secret key only)."""
    from supabase import create_client

    return create_client(
        settings.supabase_url,
        settings.supabase_secret_key.get_secret_value(),
    )


def create_livetennis_provider(settings: Settings) -> TennisHistoryProvider:
    from tennis.ingestion.providers.livetennis import LiveTennisProvider

    if settings.livetennis_api_key is None:
        raise ValueError(
            "livetennis_api_key is required for live LiveTennisAPI fetches "
            "(env: LIVETENNIS_API_KEY)"
        )
    return LiveTennisProvider(settings.livetennis_api_key.get_secret_value())


# Backward-compatible alias (deprecated).
create_api_tennis_provider = create_livetennis_provider


def run_ingest(
    *,
    date_start: date,
    date_stop: date,
    provider: TennisHistoryProvider,
    repository: TennisMatchRepository,
    dry_run: bool = False,
    include_rankings: bool = False,
    chunk_days: int = 7,
) -> TennisIngestSummary:
    """Fetch fixtures for a date window, then upsert players/aliases/matches."""
    logger.info(
        "Starting tennis ingest provider=%s start=%s stop=%s dry_run=%s",
        provider.name,
        date_start.isoformat(),
        date_stop.isoformat(),
        dry_run,
    )
    fixtures = []
    for chunk_start, chunk_stop in iter_date_chunks(
        date_start, date_stop, chunk_days=chunk_days
    ):
        fixtures.extend(
            provider.fetch_matches(date_start=chunk_start, date_stop=chunk_stop)
        )

    match_counts = repository.upsert_matches(fixtures, dry_run=dry_run)
    ranking_count = 0
    if include_rankings:
        rankings = []
        for tour in ("ATP", "WTA"):
            rankings.extend(provider.fetch_rankings(tour=tour))
        ranking_counts = repository.upsert_rankings(rankings, dry_run=dry_run)
        ranking_count = ranking_counts.rankings
        match_counts.players += ranking_counts.players
        match_counts.aliases += ranking_counts.aliases
        match_counts.skipped_ambiguous_players += (
            ranking_counts.skipped_ambiguous_players
        )

    summary = TennisIngestSummary(
        date_start=date_start.isoformat(),
        date_stop=date_stop.isoformat(),
        fixtures_fetched=len(fixtures),
        matches_normalized=len(fixtures),
        matches_upserted=match_counts.matches,
        players_upserted=match_counts.players,
        aliases_upserted=match_counts.aliases,
        rankings_upserted=ranking_count,
        skipped_ambiguous_players=match_counts.skipped_ambiguous_players,
        dry_run=dry_run,
    )
    logger.info(
        "Tennis ingest complete fixtures=%s matches_upserted=%s players=%s "
        "aliases=%s rankings=%s skipped_ambiguous=%s dry_run=%s",
        summary.fixtures_fetched,
        summary.matches_upserted,
        summary.players_upserted,
        summary.aliases_upserted,
        summary.rankings_upserted,
        summary.skipped_ambiguous_players,
        summary.dry_run,
    )
    return summary


def run_backfill_from_settings(
    *,
    season_spec: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    dry_run: bool = False,
    include_rankings: bool = False,
    allow_live: bool = False,
    settings: Settings | None = None,
    provider: TennisHistoryProvider | None = None,
    repository: TennisMatchRepository | None = None,
) -> TennisIngestSummary:
    """Convenience entry used by the CLI; clients may be injected for tests.

    Live (non-dry-run) backfill stays blocked until coverage is confirmed,
    unless ``allow_live=True`` is passed explicitly after owner sign-off.

    When ``date_from`` / ``date_to`` are set they override the season calendar
    window (useful for partial backfills instead of a full season).
    """
    seasons = (
        parse_season_spec(season_spec)
        if season_spec is not None
        else list(DEFAULT_BACKFILL_SEASONS)
    )
    if date_from is not None or date_to is not None:
        date_start = date_from or date(min(seasons), 1, 1)
        date_stop = date_to or date(max(seasons), 12, 31)
    else:
        date_start, date_stop = season_date_window(seasons)

    if not dry_run and not allow_live:
        logger.warning(LIVE_BACKFILL_BLOCK_REASON)
        return TennisIngestSummary(
            date_start=date_start.isoformat(),
            date_stop=date_stop.isoformat(),
            seasons=list(seasons),
            dry_run=False,
            live_blocked=True,
            note=LIVE_BACKFILL_BLOCK_REASON,
        )

    def _settings() -> Settings:
        return settings if settings is not None else load_settings()

    resolved_provider = (
        provider if provider is not None else create_livetennis_provider(_settings())
    )
    if repository is not None:
        resolved_repository = repository
    elif dry_run:
        resolved_repository = TennisMatchRepository(_DryRunClient())
    else:
        resolved_repository = TennisMatchRepository(create_supabase_client(_settings()))

    try:
        summary = run_ingest(
            date_start=date_start,
            date_stop=date_stop,
            provider=resolved_provider,
            repository=resolved_repository,
            dry_run=dry_run,
            include_rankings=include_rankings,
        )
    finally:
        close = getattr(resolved_provider, "close", None)
        if callable(close) and provider is None:
            close()
    summary.seasons = list(seasons)
    return summary


class _DryRunClient:
    """Placeholder client for dry-run upserts (no network I/O)."""

    def table(self, name: str) -> None:
        raise RuntimeError(f"dry-run client must not touch table={name}")
