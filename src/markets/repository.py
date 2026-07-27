"""Supabase persistence for market mappings and append-only snapshots."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from markets.mapping import MatchRow, TeamAlias
from markets.models import MarketMatchMapping, MarketSnapshot

_SNAPSHOT_CONFLICT = "source_provider,market_ticker,period_end_at,interval_minutes"
_PAGE_SIZE = 1000


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def eq(self, *args: Any, **kwargs: Any) -> Any: ...
    def order(self, *args: Any, **kwargs: Any) -> Any: ...
    def range(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class MarketRepository:
    def __init__(self, client: SupabaseClient) -> None:
        self._client = client

    def upsert_mapping(self, mapping: MarketMatchMapping) -> None:
        self._client.table("market_match_mappings").upsert(
            mapping.to_record(),
            on_conflict="market_ticker",
        ).execute()

    def upsert_mappings(self, mappings: list[MarketMatchMapping]) -> int:
        for mapping in mappings:
            self.upsert_mapping(mapping)
        return len(mappings)

    def append_snapshots(
        self,
        snapshots: list[MarketSnapshot],
        *,
        mapping: MarketMatchMapping,
    ) -> int:
        """Insert unseen periods without overwriting prior market observations."""
        self.upsert_mapping(mapping)
        if not snapshots:
            return 0
        for snapshot in snapshots:
            if snapshot.market_ticker != mapping.market_ticker:
                raise ValueError("snapshot ticker does not match explicit mapping")
            if snapshot.match_id != mapping.match_id:
                raise ValueError("snapshot match_id does not match explicit mapping")
        # Batch upsert keeps bulk archive CLI viable; conflict key stays append-only.
        self._client.table("market_snapshots").upsert(
            [snapshot.to_record() for snapshot in snapshots],
            on_conflict=_SNAPSHOT_CONFLICT,
            ignore_duplicates=True,
        ).execute()
        return len(snapshots)

    def append_live_snapshots(self, snapshots: list[MarketSnapshot]) -> int:
        """Append live point-in-time snapshots; mappings are managed separately
        by the map command, so no mapping row is required here."""
        for snapshot in snapshots:
            self._append_one(snapshot)
        return len(snapshots)

    def _append_one(self, snapshot: MarketSnapshot) -> None:
        self._client.table("market_snapshots").upsert(
            snapshot.to_record(),
            on_conflict=_SNAPSHOT_CONFLICT,
            ignore_duplicates=True,
        ).execute()

    def load_matches(self) -> list[MatchRow]:
        rows = self._paginate("matches", "id,kickoff_at,home_team_id,away_team_id,status")
        return [
            MatchRow(
                id=str(row["id"]),
                kickoff_at=_parse_datetime(row["kickoff_at"]),
                home_team_id=str(row["home_team_id"]),
                away_team_id=str(row["away_team_id"]),
                status=str(row["status"]),
            )
            for row in rows
        ]

    def load_team_aliases(self) -> list[TeamAlias]:
        rows = self._paginate("team_aliases", "team_id,name")
        return [
            TeamAlias(team_id=str(row["team_id"]), name=str(row["name"]))
            for row in rows
        ]

    def load_mappings(self) -> list[dict[str, Any]]:
        return self._paginate("market_match_mappings", "*")

    def load_mapped_1x2_mappings(self) -> list[MarketMatchMapping]:
        """Mapped markets with an explicit home/draw/away outcome."""
        mappings: list[MarketMatchMapping] = []
        for row in self.load_mappings():
            if row.get("mapping_status") != "mapped":
                continue
            outcome = row.get("contract_outcome")
            if outcome not in {"home", "draw", "away"}:
                continue
            mappings.append(
                MarketMatchMapping(
                    market_ticker=str(row["market_ticker"]),
                    mapping_status="mapped",
                    series_ticker=row.get("series_ticker"),
                    match_id=str(row["match_id"]) if row.get("match_id") else None,
                    contract_type=row.get("contract_type"),
                    contract_outcome=outcome,
                    candidate_match_ids=tuple(
                        str(value) for value in (row.get("candidate_match_ids") or [])
                    ),
                    mapping_note=row.get("mapping_note"),
                )
            )
        return mappings

    def load_mapped_prop_mappings(self) -> list[MarketMatchMapping]:
        """Mapped BTTS / total markets (contract_outcome typically null)."""
        from markets.props import select_prop_mappings_for_board

        mappings: list[MarketMatchMapping] = []
        for row in self.load_mappings():
            if row.get("mapping_status") != "mapped" or not row.get("match_id"):
                continue
            contract_type = row.get("contract_type")
            series = row.get("series_ticker")
            if contract_type not in {"btts", "total"} and series not in {
                "KXMLSBTTS",
                "KXMLSTOTAL",
            }:
                continue
            mappings.append(
                MarketMatchMapping(
                    market_ticker=str(row["market_ticker"]),
                    mapping_status="mapped",
                    series_ticker=series,
                    match_id=str(row["match_id"]),
                    contract_type=contract_type,
                    contract_outcome=None,
                    candidate_match_ids=tuple(
                        str(value) for value in (row.get("candidate_match_ids") or [])
                    ),
                    mapping_note=row.get("mapping_note"),
                )
            )
        return select_prop_mappings_for_board(mappings)

    def load_snapshots_for_ticker(self, market_ticker: str) -> list[MarketSnapshot]:
        rows = self._paginate(
            "market_snapshots",
            "*",
            eq_filters={"market_ticker": market_ticker},
            order_by=("period_end_at", False),
        )
        return [_snapshot_from_row(row) for row in rows]

    def load_snapshots_for_match(self, match_id: str) -> list[MarketSnapshot]:
        rows = self._paginate(
            "market_snapshots",
            "*",
            eq_filters={"match_id": match_id},
            order_by=("period_end_at", False),
        )
        return [_snapshot_from_row(row) for row in rows]

    def load_all_snapshots(self) -> list[MarketSnapshot]:
        rows = self._paginate(
            "market_snapshots",
            "*",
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


def _parse_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
