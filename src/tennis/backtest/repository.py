"""Supabase I/O for tennis backtests: match loads and run persistence."""

from __future__ import annotations

from typing import Any, Protocol

from tennis.features.builder import TennisMatchRecord
from tennis.features.repository import TennisFeatureRepository

DEFAULT_PAGE_SIZE = 1000


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def insert(self, *args: Any, **kwargs: Any) -> Any: ...
    def order(self, *args: Any, **kwargs: Any) -> Any: ...
    def range(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class TennisBacktestRepository:
    """Thin wrapper: reuse feature loads; persist ``tennis_backtest_runs``."""

    def __init__(
        self,
        client: SupabaseClient,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        self._client = client
        self._features = TennisFeatureRepository(client, page_size=page_size)

    def load_finished_matches(self) -> list[TennisMatchRecord]:
        return [
            match
            for match in self._features.load_matches()
            if match.is_finished and match.winner_player_id is not None
        ]

    def insert_run(self, record: dict[str, object]) -> None:
        """Append one tennis_backtest_runs row."""
        self._client.table("tennis_backtest_runs").insert(dict(record)).execute()
