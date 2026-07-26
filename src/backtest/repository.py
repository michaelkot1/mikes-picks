"""Supabase I/O boundary for backtests: paginated match loads, run persistence.

Supabase caps responses at 1000 rows by default, so ``load_finished_matches``
pages with ``order`` + ``range`` until a short page arrives — a full season
already has ~540 matches and multi-season history will exceed one page.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from features.builder import MatchRecord

DEFAULT_PAGE_SIZE = 1000


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def insert(self, *args: Any, **kwargs: Any) -> Any: ...
    def order(self, *args: Any, **kwargs: Any) -> Any: ...
    def range(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class BacktestRepository:
    def __init__(
        self,
        client: SupabaseClient,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        self._client = client
        self._page_size = page_size

    def load_all_matches(self) -> list[MatchRecord]:
        """Load every match row, paginated, in kickoff order (finished + upcoming)."""
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            result = (
                self._client.table("matches")
                .select(
                    "id,season,kickoff_at,home_team_id,away_team_id,"
                    "status,home_score,away_score"
                )
                .order("kickoff_at")
                .order("id")
                .range(offset, offset + self._page_size - 1)
                .execute()
            )
            page = getattr(result, "data", None) or []
            rows.extend(page)
            if len(page) < self._page_size:
                break
            offset += self._page_size
        return [
            MatchRecord(
                id=str(row["id"]),
                season=int(row["season"]),
                kickoff_at=_parse_datetime(row["kickoff_at"]),
                home_team_id=str(row["home_team_id"]),
                away_team_id=str(row["away_team_id"]),
                status=str(row["status"]),
                home_score=_optional_int(row.get("home_score")),
                away_score=_optional_int(row.get("away_score")),
            )
            for row in rows
        ]

    def load_finished_matches(self) -> list[MatchRecord]:
        """Load every match, paginated, and keep only finished ones."""
        return [match for match in self.load_all_matches() if match.is_finished]

    def insert_run(self, record: dict[str, object]) -> None:
        """Append one backtest_runs row; every reported number lives here."""
        self._client.table("backtest_runs").insert(dict(record)).execute()


def _parse_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _optional_int(value: object) -> int | None:
    return None if value is None else int(value)
