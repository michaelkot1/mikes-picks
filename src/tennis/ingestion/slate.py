"""Kalshi-first slate ingest: today's bettable players → focused LiveTennis fetch.

Live/ops path is **today-player scoped**: Kalshi open markets filtered with
``today_only=True``, scheduled fixtures gated to UTC today, and history
limited to ``default_slate_history_window`` (not full-season). Full-season
``backfill --seasons`` remains the explicit escape hatch for research /
walk-forward feature builds.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone, timedelta

from settings import Settings, load_settings
from tennis.ingestion.models import NormalizedTennisMatch, TennisSlateIngestSummary
from tennis.ingestion.name_match import dedupe_matches, filter_matches_for_slate
from tennis.ingestion.pipeline import (
    LIVE_BACKFILL_BLOCK_REASON,
    create_livetennis_provider,
    create_supabase_client,
)
from tennis.ingestion.providers.base import TennisHistoryProvider
from tennis.ingestion.repository import TennisMatchRepository
from tennis.markets.discovery import extract_slate_from_markets, fetch_open_tennis_markets

logger = logging.getLogger(__name__)

# LiveTennis history feed starts late April 2026 per provider docs.
LIVETENNIS_HISTORY_EARLIEST = date(2026, 4, 1)
DEFAULT_SLATE_HISTORY_DAYS = 60


def default_slate_history_window(
    *,
    today: date | None = None,
    history_days: int = DEFAULT_SLATE_HISTORY_DAYS,
) -> tuple[date, date]:
    """Narrow history window for slate players (not full-season chunks)."""
    stop = today or date.today()
    start = max(LIVETENNIS_HISTORY_EARLIEST, stop - timedelta(days=history_days))
    return start, stop


def fetch_kalshi_slate(
    settings: Settings,
    *,
    today: date | None = None,
    today_only: bool = True,
) -> tuple[list[str], list[str]]:
    """Discover open Kalshi tennis markets (today-token filter by default)."""
    markets = fetch_open_tennis_markets(settings)
    return extract_slate_from_markets(
        markets, today=today, today_only=today_only
    )


def filter_scheduled_matches_for_utc_today(
    matches: list[NormalizedTennisMatch],
    *,
    today: date | None = None,
) -> list[NormalizedTennisMatch]:
    """Optional second gate: keep scheduled fixtures starting on UTC today."""
    target = today or datetime.now(timezone.utc).date()
    return [
        match
        for match in matches
        if match.scheduled_start_at.astimezone(timezone.utc).date() == target
    ]


def run_slate_ingest(
    *,
    player_names: list[str],
    kalshi_events: list[str],
    provider: TennisHistoryProvider,
    repository: TennisMatchRepository,
    date_start: date,
    date_stop: date,
    dry_run: bool = False,
    include_scheduled: bool = True,
    today: date | None = None,
    today_only: bool = True,
) -> TennisSlateIngestSummary:
    """Fetch live/scheduled + narrow history for Kalshi slate players only."""
    slate_set = set(player_names)
    slate_today = today or datetime.now(timezone.utc).date()
    logger.info(
        "Starting slate ingest players=%s events=%s history=%s..%s dry_run=%s",
        len(player_names),
        len(kalshi_events),
        date_start.isoformat(),
        date_stop.isoformat(),
        dry_run,
    )

    live_matches: list[NormalizedTennisMatch] = []
    scheduled_matches: list[NormalizedTennisMatch] = []
    history_matches: list[NormalizedTennisMatch] = []

    fetch_status = getattr(provider, "fetch_status_matches", None)
    if callable(fetch_status):
        try:
            live_matches = fetch_status(status="live")
        except Exception as exc:  # noqa: BLE001 - log and continue
            logger.warning("LiveTennis live fetch failed (%s); continuing", type(exc).__name__)
        if include_scheduled:
            for status in ("scheduled", "upcoming"):
                try:
                    scheduled_matches.extend(fetch_status(status=status))
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "LiveTennis %s fetch skipped (%s)", status, type(exc).__name__
                    )
            # Second gate: scheduled/upcoming fixtures limited to UTC today
            # unless today_only=False (--all-open paper-demo path).
            if today_only:
                scheduled_matches = filter_scheduled_matches_for_utc_today(
                    scheduled_matches, today=slate_today
                )

    history_matches = provider.fetch_matches(date_start=date_start, date_stop=date_stop)

    all_fetched = dedupe_matches(live_matches + scheduled_matches + history_matches)
    kept = filter_matches_for_slate(all_fetched, slate_set)
    kept = dedupe_matches(kept)

    counts = repository.upsert_matches(kept, dry_run=dry_run)

    summary = TennisSlateIngestSummary(
        kalshi_events=list(kalshi_events),
        player_names=list(player_names),
        date_start=date_start.isoformat(),
        date_stop=date_stop.isoformat(),
        live_matches_fetched=len(live_matches),
        scheduled_matches_fetched=len(scheduled_matches),
        history_matches_fetched=len(history_matches),
        fixtures_fetched=len(all_fetched),
        fixtures_kept=len(kept),
        matches_upserted=counts.matches,
        players_upserted=counts.players,
        aliases_upserted=counts.aliases,
        skipped_ambiguous_players=counts.skipped_ambiguous_players,
        dry_run=dry_run,
    )
    logger.info(
        "Slate ingest complete events=%s players=%s fetched=%s kept=%s upserted=%s",
        len(kalshi_events),
        len(player_names),
        summary.fixtures_fetched,
        summary.fixtures_kept,
        summary.matches_upserted,
    )
    return summary


def run_slate_from_settings(
    *,
    dry_run: bool = False,
    allow_live: bool = False,
    date_from: date | None = None,
    date_to: date | None = None,
    history_days: int = DEFAULT_SLATE_HISTORY_DAYS,
    settings: Settings | None = None,
    provider: TennisHistoryProvider | None = None,
    repository: TennisMatchRepository | None = None,
    kalshi_markets: list[dict] | None = None,
    today: date | None = None,
    today_only: bool = True,
) -> TennisSlateIngestSummary:
    """CLI entry: discover Kalshi slate, fetch focused LiveTennis, upsert."""
    if not dry_run and not allow_live:
        logger.warning(LIVE_BACKFILL_BLOCK_REASON)
        start, stop = default_slate_history_window(history_days=history_days)
        if date_from is not None:
            start = date_from
        if date_to is not None:
            stop = date_to
        return TennisSlateIngestSummary(
            date_start=start.isoformat(),
            date_stop=stop.isoformat(),
            dry_run=False,
            live_blocked=True,
            note=LIVE_BACKFILL_BLOCK_REASON,
        )

    resolved_settings = settings if settings is not None else load_settings()
    slate_today = today or datetime.now(timezone.utc).date()

    if kalshi_markets is not None:
        player_names, kalshi_events = extract_slate_from_markets(
            kalshi_markets, today=slate_today, today_only=today_only
        )
    else:
        player_names, kalshi_events = fetch_kalshi_slate(
            resolved_settings, today=slate_today, today_only=today_only
        )

    if not player_names:
        start, stop = default_slate_history_window(history_days=history_days)
        if date_from is not None:
            start = date_from
        if date_to is not None:
            stop = date_to
        return TennisSlateIngestSummary(
            kalshi_events=kalshi_events,
            player_names=[],
            date_start=start.isoformat(),
            date_stop=stop.isoformat(),
            dry_run=dry_run,
            note="No open Kalshi tennis markets found; nothing to ingest.",
        )

    if date_from is not None and date_to is not None:
        date_start, date_stop = date_from, date_to
    elif date_from is not None:
        date_start, date_stop = date_from, date.today()
    elif date_to is not None:
        date_start, _ = default_slate_history_window(history_days=history_days)
        date_stop = date_to
    else:
        date_start, date_stop = default_slate_history_window(history_days=history_days)

    resolved_provider = (
        provider
        if provider is not None
        else create_livetennis_provider(resolved_settings)
    )
    if repository is not None:
        resolved_repository = repository
    elif dry_run:
        from tennis.ingestion.pipeline import _DryRunClient

        resolved_repository = TennisMatchRepository(_DryRunClient())
    else:
        resolved_repository = TennisMatchRepository(
            create_supabase_client(resolved_settings)
        )

    try:
        return run_slate_ingest(
            player_names=player_names,
            kalshi_events=kalshi_events,
            provider=resolved_provider,
            repository=resolved_repository,
            date_start=date_start,
            date_stop=date_stop,
            dry_run=dry_run,
            today=slate_today,
            today_only=today_only,
        )
    finally:
        close = getattr(resolved_provider, "close", None)
        if callable(close) and provider is None:
            close()
