"""Normalized Kalshi market history with strict pre-kickoff selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, Literal

MappingStatus = Literal["mapped", "unmapped", "ambiguous"]
ContractOutcome = Literal["home", "draw", "away"]


@dataclass(frozen=True)
class MarketMatchMapping:
    market_ticker: str
    mapping_status: MappingStatus
    series_ticker: str | None = None
    match_id: str | None = None
    contract_type: str | None = None
    contract_outcome: ContractOutcome | None = None
    candidate_match_ids: tuple[str, ...] = ()
    mapping_note: str | None = None

    def __post_init__(self) -> None:
        if (self.mapping_status == "mapped") != (self.match_id is not None):
            raise ValueError("only mapped markets may have exactly one match_id")
        if self.contract_outcome is not None and self.mapping_status != "mapped":
            raise ValueError("contract_outcome requires a mapped market")

    def to_record(self) -> dict[str, object]:
        return {
            "market_ticker": self.market_ticker,
            "series_ticker": self.series_ticker,
            "match_id": self.match_id,
            "mapping_status": self.mapping_status,
            "contract_type": self.contract_type,
            "contract_outcome": self.contract_outcome,
            "candidate_match_ids": list(self.candidate_match_ids),
            "mapping_note": self.mapping_note,
            "updated_at": _iso_utc(datetime.now(timezone.utc)),
        }


@dataclass(frozen=True)
class MarketSnapshot:
    """One market observation: an archived candlestick or a live point-in-time.

    Live snapshots use ``interval_minutes=0`` with
    ``period_start_at == period_end_at == observed_at`` — a zero-width
    "candle" keeps the append-only uniqueness key
    (provider, ticker, period_end_at, interval) working unchanged. The
    point-in-time quote fields (``yes_bid``/``yes_ask``/``no_bid``/``no_ask``
    and ``order_book_summary``) are only populated for live snapshots;
    candlesticks populate the ``*_close`` fields instead.
    """

    market_ticker: str
    period_start_at: datetime
    period_end_at: datetime
    interval_minutes: int
    yes_bid_close: Decimal | None
    yes_ask_close: Decimal | None
    price_open: Decimal | None
    price_high: Decimal | None
    price_low: Decimal | None
    price_close: Decimal | None
    price_mean: Decimal | None
    volume: Decimal
    open_interest: Decimal
    raw_payload: dict[str, Any]
    match_id: str | None = None
    source_provider: str = "kalshi"
    yes_bid: Decimal | None = None
    yes_ask: Decimal | None = None
    no_bid: Decimal | None = None
    no_ask: Decimal | None = None
    order_book_summary: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.interval_minutes == 0:
            if self.period_start_at != self.period_end_at:
                raise ValueError(
                    "live snapshots (interval 0) must be zero-width periods"
                )
        elif self.period_start_at >= self.period_end_at:
            raise ValueError("candlestick period_start_at must precede period_end_at")

    @property
    def observed_at(self) -> datetime:
        return self.period_end_at

    def to_record(self) -> dict[str, object]:
        return {
            "source_provider": self.source_provider,
            "market_ticker": self.market_ticker,
            "match_id": self.match_id,
            "observed_at": _iso_utc(self.observed_at),
            "period_start_at": _iso_utc(self.period_start_at),
            "period_end_at": _iso_utc(self.period_end_at),
            "interval_minutes": self.interval_minutes,
            "yes_bid_close": _decimal_string(self.yes_bid_close),
            "yes_ask_close": _decimal_string(self.yes_ask_close),
            "price_open": _decimal_string(self.price_open),
            "price_high": _decimal_string(self.price_high),
            "price_low": _decimal_string(self.price_low),
            "price_close": _decimal_string(self.price_close),
            "price_mean": _decimal_string(self.price_mean),
            "volume": str(self.volume),
            "open_interest": str(self.open_interest),
            "raw_payload": self.raw_payload,
            "yes_bid": _decimal_string(self.yes_bid),
            "yes_ask": _decimal_string(self.yes_ask),
            "no_bid": _decimal_string(self.no_bid),
            "no_ask": _decimal_string(self.no_ask),
            "order_book_summary": self.order_book_summary,
        }


def snapshots_strictly_before(
    snapshots: Iterable[MarketSnapshot],
    kickoff_at: datetime,
) -> list[MarketSnapshot]:
    """Exclude intervals ending at kickoff and all settlement/post-game data."""
    kickoff = _as_utc(kickoff_at)
    return sorted(
        (
            snapshot
            for snapshot in snapshots
            if _as_utc(snapshot.period_end_at) < kickoff
        ),
        key=lambda snapshot: snapshot.period_end_at,
    )


def latest_snapshot_before(
    snapshots: Iterable[MarketSnapshot],
    kickoff_at: datetime,
) -> MarketSnapshot | None:
    eligible = snapshots_strictly_before(snapshots, kickoff_at)
    return eligible[-1] if eligible else None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("market timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return _as_utc(value).isoformat().replace("+00:00", "Z")


def _decimal_string(value: Decimal | None) -> str | None:
    return None if value is None else str(value)
