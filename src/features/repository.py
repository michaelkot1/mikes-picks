"""Supabase I/O boundary for feature and rating materialization."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from features.builder import FeatureRow, MatchRecord
from features.ratings import RatingState
from features.validation import validate_feature_rows


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


class FeatureRepository:
    def __init__(self, client: SupabaseClient) -> None:
        self._client = client

    def load_matches(self) -> list[MatchRecord]:
        result = (
            self._client.table("matches")
            .select(
                "id,season,kickoff_at,home_team_id,away_team_id,"
                "status,home_score,away_score"
            )
            .execute()
        )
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
            for row in (getattr(result, "data", None) or [])
        ]

    def upsert_features(
        self,
        rows: list[FeatureRow],
        *,
        matches: list[MatchRecord],
    ) -> int:
        validate_feature_rows(rows, matches)
        for row in rows:
            self._client.table("features").upsert(
                row.to_record(),
                on_conflict="match_id,feature_set_version,as_of_at",
            ).execute()
        return len(rows)

    def upsert_rating_states(self, states: list[RatingState]) -> int:
        for state in states:
            self._client.table("ratings_state").upsert(
                state.to_record(),
                on_conflict="team_id,as_of_at,model_version",
            ).execute()
        return len(states)


def _parse_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _optional_int(value: object) -> int | None:
    return None if value is None else int(value)
