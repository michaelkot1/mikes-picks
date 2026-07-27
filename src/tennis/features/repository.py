"""Supabase I/O boundary for tennis feature and rating materialization."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Protocol

from tennis.features.builder import FeatureRow, RankingRecord, TennisMatchRecord
from tennis.features.ratings import RatingState
from tennis.features.validation import validate_feature_rows


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class TennisFeatureRepository:
    def __init__(self, client: SupabaseClient) -> None:
        self._client = client

    def load_matches(self) -> list[TennisMatchRecord]:
        result = (
            self._client.table("tennis_matches")
            .select(
                "id,season,scheduled_start_at,player_a_id,player_b_id,"
                "status,surface,set_scores,winner_player_id,"
                "is_retirement,is_walkover"
            )
            .execute()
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
            )
            for row in (getattr(result, "data", None) or [])
        ]

    def load_rankings(self) -> list[RankingRecord]:
        result = (
            self._client.table("tennis_rankings")
            .select("player_id,as_of_date,tour,rank,points")
            .execute()
        )
        return [
            RankingRecord(
                player_id=str(row["player_id"]),
                as_of_date=_parse_date(row["as_of_date"]),
                tour=str(row["tour"]),
                rank=int(row["rank"]),
                points=_optional_int(row.get("points")),
            )
            for row in (getattr(result, "data", None) or [])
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
