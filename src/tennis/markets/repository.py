"""Supabase persistence for tennis market mappings and append-only snapshots.

Tables: ``tennis_market_match_mappings``, ``tennis_market_snapshots``.
Never writes to soccer ``market_*`` tables.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Protocol

from markets.models import MarketSnapshot
from tennis.markets.mapping import TennisMatchRow, TennisPlayerAlias
from tennis.markets.models import TennisMarketMatchMapping

_SNAPSHOT_CONFLICT = "source_provider,market_ticker,period_end_at,interval_minutes"
_PAGE_SIZE = 1000
_MAPPINGS_TABLE = "tennis_market_match_mappings"
_SNAPSHOTS_TABLE = "tennis_market_snapshots"


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def eq(self, *args: Any, **kwargs: Any) -> Any: ...
    def gte(self, *args: Any, **kwargs: Any) -> Any: ...
    def lt(self, *args: Any, **kwargs: Any) -> Any: ...
    def order(self, *args: Any, **kwargs: Any) -> Any: ...
    def range(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class TennisMarketRepository:
    def __init__(self, client: SupabaseClient) -> None:
        self._client = client

    def upsert_mapping(self, mapping: TennisMarketMatchMapping) -> None:
        self._client.table(_MAPPINGS_TABLE).upsert(
            mapping.to_record(),
            on_conflict="market_ticker",
        ).execute()

    def upsert_mappings(self, mappings: list[TennisMarketMatchMapping]) -> int:
        for mapping in mappings:
            self.upsert_mapping(mapping)
        return len(mappings)

    def append_live_snapshots(self, snapshots: list[MarketSnapshot]) -> int:
        """Append live point-in-time snapshots (idempotent on conflict key)."""
        for snapshot in snapshots:
            self._append_one(snapshot)
        return len(snapshots)

    def _append_one(self, snapshot: MarketSnapshot) -> None:
        self._client.table(_SNAPSHOTS_TABLE).upsert(
            snapshot.to_record(),
            on_conflict=_SNAPSHOT_CONFLICT,
            ignore_duplicates=True,
        ).execute()

    def load_player_aliases(self) -> list[TennisPlayerAlias]:
        rows = self._paginate(
            "tennis_player_aliases",
            "player_id,name,source_provider",
        )
        return [
            TennisPlayerAlias(
                player_id=str(row["player_id"]),
                name=str(row["name"]),
                source_provider=str(row.get("source_provider") or ""),
            )
            for row in rows
        ]

    def load_matches(
        self,
        *,
        today: date | None = None,
        today_only: bool = False,
    ) -> list[TennisMatchRow]:
        """Load tennis matches; optionally restrict to UTC ``today`` schedule day."""
        eq_filters: dict[str, Any] | None = None
        rows = self._paginate(
            "tennis_matches",
            "id,scheduled_start_at,player_a_id,player_b_id,status,set_scores,"
            "tournament_name,surface,winner_player_id",
            eq_filters=eq_filters,
            order_by=("scheduled_start_at", False),
        )
        matches = [
            TennisMatchRow(
                id=str(row["id"]),
                scheduled_start_at=_parse_datetime(row["scheduled_start_at"]),
                player_a_id=str(row["player_a_id"]),
                player_b_id=str(row["player_b_id"]),
                status=str(row["status"]),
                set_scores=row.get("set_scores"),
                tournament_name=_optional_text(row.get("tournament_name")),
                surface=_optional_text(row.get("surface")),
                winner_player_id=_optional_text(row.get("winner_player_id")),
            )
            for row in rows
        ]
        if not today_only:
            return matches
        # Include today+1 UTC: Kalshi's event date token is US-local; late
        # starts can land on the next UTC calendar day (same as mapping).
        target = today or datetime.now(timezone.utc).date()
        days = {target, target + timedelta(days=1)}
        return [
            m
            for m in matches
            if m.scheduled_start_at.astimezone(timezone.utc).date() in days
        ]

    def load_mappings(self) -> list[dict[str, Any]]:
        return self._paginate(_MAPPINGS_TABLE, "*")

    def load_mapped_match_id(self, market_ticker: str) -> str | None:
        for row in self.load_mappings():
            if (
                row.get("market_ticker") == market_ticker
                and row.get("mapping_status") == "mapped"
            ):
                value = row.get("match_id")
                return str(value) if value else None
        return None

    def load_snapshots_for_ticker(self, market_ticker: str) -> list[MarketSnapshot]:
        rows = self._paginate(
            _SNAPSHOTS_TABLE,
            "*",
            eq_filters={"market_ticker": market_ticker},
            order_by=("period_end_at", False),
        )
        return [_snapshot_from_row(row) for row in rows]

    def _paginate(
        self,
        table: str,
        columns: str,
        *,
        eq_filters: dict[str, Any] | None = None,
        order_by: tuple[str, bool] | None = None,
        page_size: int = _PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        start = 0
        while True:
            query = self._client.table(table).select(columns)
            for column, value in (eq_filters or {}).items():
                query = query.eq(column, value)
            if order_by is not None:
                column, desc = order_by
                query = query.order(column, desc=desc)
            result = query.range(start, start + page_size - 1).execute()
            batch = list(getattr(result, "data", None) or [])
            rows.extend(batch)
            if len(batch) < page_size:
                break
            start += page_size
        return rows


def _snapshot_from_row(row: dict[str, Any]) -> MarketSnapshot:
    return MarketSnapshot(
        market_ticker=str(row["market_ticker"]),
        period_start_at=_parse_datetime(row["period_start_at"]),
        period_end_at=_parse_datetime(row["period_end_at"]),
        interval_minutes=int(row["interval_minutes"]),
        yes_bid_close=_optional_decimal(row.get("yes_bid_close")),
        yes_ask_close=_optional_decimal(row.get("yes_ask_close")),
        price_open=_optional_decimal(row.get("price_open")),
        price_high=_optional_decimal(row.get("price_high")),
        price_low=_optional_decimal(row.get("price_low")),
        price_close=_optional_decimal(row.get("price_close")),
        price_mean=_optional_decimal(row.get("price_mean")),
        volume=Decimal(str(row.get("volume") or "0")),
        open_interest=Decimal(str(row.get("open_interest") or "0")),
        raw_payload=dict(row.get("raw_payload") or {}),
        match_id=str(row["match_id"]) if row.get("match_id") else None,
        source_provider=str(row.get("source_provider") or "kalshi"),
        yes_bid=_optional_decimal(row.get("yes_bid")),
        yes_ask=_optional_decimal(row.get("yes_ask")),
        no_bid=_optional_decimal(row.get("no_bid")),
        no_ask=_optional_decimal(row.get("no_ask")),
        order_book_summary=row.get("order_book_summary"),
    )


def _optional_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
