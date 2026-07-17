"""Supabase persistence for predictions, edges, and paper ledger."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from signals.models import EdgeObservation, PaperFill, PositionState, Prediction

_PAGE_SIZE = 1000


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def insert(self, *args: Any, **kwargs: Any) -> Any: ...
    def eq(self, *args: Any, **kwargs: Any) -> Any: ...
    def order(self, *args: Any, **kwargs: Any) -> Any: ...
    def range(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class SignalRepository:
    def __init__(self, client: SupabaseClient) -> None:
        self._client = client

    def upsert_prediction(self, prediction: Prediction) -> None:
        self._client.table("predictions").upsert(
            prediction.to_record(),
            on_conflict="match_id,model_version,predicted_at",
        ).execute()

    def upsert_predictions(self, predictions: list[Prediction]) -> int:
        for prediction in predictions:
            self.upsert_prediction(prediction)
        return len(predictions)

    def append_edge(self, edge: EdgeObservation) -> None:
        self._client.table("edge_observations").upsert(
            edge.to_record(),
            on_conflict="match_id,market_ticker,model_version,observed_at",
            ignore_duplicates=True,
        ).execute()

    def append_edges(self, edges: list[EdgeObservation]) -> int:
        for edge in edges:
            self.append_edge(edge)
        return len(edges)

    def append_paper_trade(self, position: PositionState) -> None:
        """Insert a paper trade; duplicate trade_key is ignored (idempotent)."""
        self._client.table("paper_trades").upsert(
            position.to_trade_record(),
            on_conflict="trade_key",
            ignore_duplicates=True,
        ).execute()

    def append_paper_fill(self, fill: PaperFill) -> None:
        self._client.table("paper_fills").upsert(
            fill.to_record(),
            on_conflict="fill_key",
            ignore_duplicates=True,
        ).execute()

    def append_paper_result(
        self,
        positions: list[PositionState],
        fills: list[PaperFill],
    ) -> tuple[int, int]:
        for position in positions:
            self.append_paper_trade(position)
        for fill in fills:
            self.append_paper_fill(fill)
        return len(positions), len(fills)

    def load_predictions(self, *, model_version: str | None = None) -> list[dict[str, Any]]:
        filters = {"model_version": model_version} if model_version else None
        return self._paginate("predictions", "*", eq_filters=filters)

    def load_edges(self) -> list[dict[str, Any]]:
        return self._paginate("edge_observations", "*")

    def load_paper_trades(self) -> list[dict[str, Any]]:
        return self._paginate("paper_trades", "*")

    def _paginate(
        self,
        table: str,
        columns: str,
        *,
        eq_filters: dict[str, Any] | None = None,
        page_size: int = _PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        start = 0
        while True:
            query = self._client.table(table).select(columns)
            for column, value in (eq_filters or {}).items():
                query = query.eq(column, value)
            result = query.range(start, start + page_size - 1).execute()
            batch = list(getattr(result, "data", None) or [])
            rows.extend(batch)
            if len(batch) < page_size:
                break
            start += page_size
        return rows
