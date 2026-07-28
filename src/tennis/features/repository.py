"""Supabase I/O boundary for tennis feature and rating materialization.

Supabase caps responses at 1000 rows by default, so ``load_matches`` and
``load_rankings`` page with ``order`` + ``range`` until a short page arrives.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Protocol

from tennis.features.builder import FeatureRow, RankingRecord, TennisMatchRecord
from tennis.features.ratings import RatingState
from tennis.features.validation import validate_feature_rows

DEFAULT_PAGE_SIZE = 1000


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def order(self, *args: Any, **kwargs: Any) -> Any: ...
    def range(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class TennisFeatureRepository:
    def __init__(
        self,
        client: SupabaseClient,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> None:
        self._client = client
        self._page_size = page_size

    def load_matches(self) -> list[TennisMatchRecord]:
        rows = self._paginate(
            "tennis_matches",
            "id,season,scheduled_start_at,player_a_id,player_b_id,"
            "status,surface,set_scores,winner_player_id,"
            "is_retirement,is_walkover,best_of",
            order_columns=("scheduled_start_at", "id"),
        )
        return [
            TennisMatchRecord(
                id=str(row["id"]),
                season=int(row["season"]),
                scheduled_start_at=_parse_datetime(row["scheduled_start_at"]),
                player_a_id=str(row["player_a_id"]),
                player_b_id=str(row["player_b_id"]),
                status=str(row["status"]),
                surface=_optional_str(row.get("surface")),
                set_scores=_optional_set_scores(row.get("set_scores")),
                winner_player_id=_optional_str(row.get("winner_player_id")),
                is_retirement=bool(row.get("is_retirement") or False),
                is_walkover=bool(row.get("is_walkover") or False),
                best_of=_optional_int(row.get("best_of")),
            )
            for row in rows
        ]

    def load_rankings(self) -> list[RankingRecord]:
        # Prefer explicit ``captured_at`` (ingest instant); fall back to
        # ``updated_at`` for rows written before T9-F4.
        rows = self._paginate(
            "tennis_rankings",
            "player_id,as_of_date,tour,rank,points,captured_at,updated_at",
            order_columns=("as_of_date", "player_id"),
        )
        return [
            RankingRecord(
                player_id=str(row["player_id"]),
                as_of_date=_parse_date(row["as_of_date"]),
                tour=str(row["tour"]),
                rank=int(row["rank"]),
                points=_optional_int(row.get("points")),
                captured_at=_ranking_capture_instant(row),
            )
            for row in rows
        ]

    def upsert_features(
        self,
        rows: list[FeatureRow],
        *,
        matches: list[TennisMatchRecord],
    ) -> int:
        validate_feature_rows(rows, matches)
        for row in rows:
            self._client.table("tennis_features").upsert(
                row.to_record(),
                on_conflict="match_id,feature_set_version,as_of_at",
            ).execute()
        return len(rows)

    def upsert_rating_states(self, states: list[RatingState]) -> int:
        for state in states:
            self._client.table("tennis_ratings_state").upsert(
                state.to_record(),
                on_conflict="player_id,as_of_at,model_version",
            ).execute()
        return len(states)

    def _paginate(
        self,
        table: str,
        columns: str,
        *,
        order_columns: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            query = self._client.table(table).select(columns)
            for column in order_columns:
                query = query.order(column)
            result = query.range(offset, offset + self._page_size - 1).execute()
            page = getattr(result, "data", None) or []
            rows.extend(page)
            if len(page) < self._page_size:
                break
            offset += self._page_size
        return rows


def _parse_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _parse_date(value: object) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, str):
        raise ValueError(f"expected ISO date, got {value!r}")
    return date.fromisoformat(value[:10])


def _ranking_capture_instant(row: dict[str, Any]) -> datetime | None:
    explicit = _optional_datetime(row.get("captured_at"))
    if explicit is not None:
        return explicit
    return _optional_datetime(row.get("updated_at"))


def _optional_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    parsed = _parse_datetime(value)
    # Postgres timestamptz columns are UTC; naive values come from fixtures.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _optional_int(value: object) -> int | None:
    return None if value is None else int(value)


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_set_scores(value: object) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, dict)]
    return None
