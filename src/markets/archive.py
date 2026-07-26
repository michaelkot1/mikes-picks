"""Bulk settled-candle archive into append-only ``market_snapshots``.

Scope is deliberately narrow: mapped ``KXMLSGAME`` 1X2 contracts only.
Candlestick ranges end strictly before kickoff so consumers never see
post-kickoff leakage from this path. Interval default is 60 minutes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from markets.kalshi import KalshiHistoricalClient
from markets.mapping import MatchRow
from markets.models import MarketMatchMapping, MarketSnapshot, snapshots_strictly_before
from markets.repository import MarketRepository

GAME_SERIES_TICKER = "KXMLSGAME"
DEFAULT_INTERVAL_MINUTES = 60
DEFAULT_LOOKBACK_HOURS = 168  # 7 days of pre-kickoff candles


class HistoricalFetcher(Protocol):
    def fetch_candlesticks(
        self,
        *,
        ticker: str,
        start_at: datetime,
        end_at: datetime,
        interval_minutes: int = 60,
        match_id: str | None = None,
    ) -> list[MarketSnapshot]: ...


@dataclass(frozen=True)
class ArchiveTickerResult:
    market_ticker: str
    match_id: str
    kickoff_at: datetime
    fetched: int
    appended: int
    rejected_post_kickoff: int
    skipped_reason: str | None = None


def select_mapped_game_1x2(
    mappings: list[MarketMatchMapping],
    *,
    series_ticker: str = GAME_SERIES_TICKER,
) -> list[MarketMatchMapping]:
    """Keep mapped KXMLSGAME home/draw/away contracts only (no BTTS/totals)."""
    selected: list[MarketMatchMapping] = []
    for mapping in mappings:
        if mapping.mapping_status != "mapped":
            continue
        if mapping.series_ticker != series_ticker:
            continue
        if mapping.contract_outcome not in {"home", "draw", "away"}:
            continue
        if mapping.match_id is None:
            continue
        selected.append(mapping)
    return selected


def clamp_end_before_kickoff(kickoff_at: datetime) -> datetime:
    """Exclusive archive end: one second before kickoff (UTC)."""
    kickoff = kickoff_at if kickoff_at.tzinfo else kickoff_at.replace(tzinfo=timezone.utc)
    return kickoff.astimezone(timezone.utc) - timedelta(seconds=1)


def filter_pre_kickoff(
    snapshots: list[MarketSnapshot],
    *,
    kickoff_at: datetime,
) -> tuple[list[MarketSnapshot], int]:
    """Drop any candle with period_end_at >= kickoff; return (kept, rejected)."""
    kept = snapshots_strictly_before(snapshots, kickoff_at)
    return kept, len(snapshots) - len(kept)


def archive_mapped_candlesticks(
    *,
    client: HistoricalFetcher,
    repository: MarketRepository,
    mappings: list[MarketMatchMapping],
    matches_by_id: dict[str, MatchRow],
    interval_minutes: int = DEFAULT_INTERVAL_MINUTES,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    series_ticker: str = GAME_SERIES_TICKER,
) -> dict[str, object]:
    """Fetch pre-kickoff candles for each mapped game 1X2 ticker and append."""
    selected = select_mapped_game_1x2(mappings, series_ticker=series_ticker)
    results: list[ArchiveTickerResult] = []
    total_fetched = 0
    total_appended = 0
    total_rejected = 0
    failed: list[str] = []

    for mapping in selected:
        assert mapping.match_id is not None
        match = matches_by_id.get(mapping.match_id)
        if match is None:
            results.append(
                ArchiveTickerResult(
                    market_ticker=mapping.market_ticker,
                    match_id=mapping.match_id,
                    kickoff_at=datetime.min.replace(tzinfo=timezone.utc),
                    fetched=0,
                    appended=0,
                    rejected_post_kickoff=0,
                    skipped_reason="match_not_found",
                )
            )
            continue

        end_at = clamp_end_before_kickoff(match.kickoff_at)
        start_at = end_at - timedelta(hours=lookback_hours)
        if start_at >= end_at:
            results.append(
                ArchiveTickerResult(
                    market_ticker=mapping.market_ticker,
                    match_id=mapping.match_id,
                    kickoff_at=match.kickoff_at,
                    fetched=0,
                    appended=0,
                    rejected_post_kickoff=0,
                    skipped_reason="invalid_window",
                )
            )
            continue

        try:
            fetched = client.fetch_candlesticks(
                ticker=mapping.market_ticker,
                start_at=start_at,
                end_at=end_at,
                interval_minutes=interval_minutes,
                match_id=mapping.match_id,
            )
            kept, rejected = filter_pre_kickoff(
                fetched, kickoff_at=match.kickoff_at
            )
            appended = repository.append_snapshots(kept, mapping=mapping)
        except Exception:  # noqa: BLE001 - keep archiving other tickers
            failed.append(mapping.market_ticker)
            results.append(
                ArchiveTickerResult(
                    market_ticker=mapping.market_ticker,
                    match_id=mapping.match_id,
                    kickoff_at=match.kickoff_at,
                    fetched=0,
                    appended=0,
                    rejected_post_kickoff=0,
                    skipped_reason="fetch_or_persist_failed",
                )
            )
            continue

        total_fetched += len(fetched)
        total_appended += appended
        total_rejected += rejected
        results.append(
            ArchiveTickerResult(
                market_ticker=mapping.market_ticker,
                match_id=mapping.match_id,
                kickoff_at=match.kickoff_at,
                fetched=len(fetched),
                appended=appended,
                rejected_post_kickoff=rejected,
            )
        )

    return {
        "command": "archive-settled",
        "series_ticker": series_ticker,
        "interval_minutes": interval_minutes,
        "lookback_hours": lookback_hours,
        "tickers_selected": len(selected),
        "tickers_processed": len(results),
        "snapshots_fetched": total_fetched,
        "snapshots_appended": total_appended,
        "snapshots_rejected_post_kickoff": total_rejected,
        "failed_tickers": failed,
        "per_ticker": [
            {
                "market_ticker": row.market_ticker,
                "match_id": row.match_id,
                "kickoff_at": row.kickoff_at.isoformat(),
                "fetched": row.fetched,
                "appended": row.appended,
                "rejected_post_kickoff": row.rejected_post_kickoff,
                "skipped_reason": row.skipped_reason,
            }
            for row in results
        ],
    }


def build_historical_client(
    base_url: str, *, timeout_seconds: float = 120.0
) -> KalshiHistoricalClient:
    import httpx

    return KalshiHistoricalClient(
        client=httpx.Client(base_url=base_url, timeout=timeout_seconds)
    )
