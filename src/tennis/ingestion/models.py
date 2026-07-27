"""Provider-neutral normalized tennis ingestion models."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class NormalizedPlayer(BaseModel):
    """A player identity as seen from a single provider."""

    model_config = ConfigDict(frozen=True)

    source_provider: str
    external_player_id: str
    name: str
    tour: str | None = None
    country: str | None = None

    @field_validator("source_provider", "external_player_id", "name")
    @classmethod
    def _nonempty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must be non-empty")
        return cleaned

    @field_validator("tour")
    @classmethod
    def _tour(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if cleaned not in {"ATP", "WTA"}:
            raise ValueError("tour must be ATP or WTA")
        return cleaned


class NormalizedTennisMatch(BaseModel):
    """A singles fixture ready for upsert into tennis_matches."""

    model_config = ConfigDict(frozen=True)

    source_provider: str
    external_id: str
    season: int
    scheduled_start_at: datetime
    player_a: NormalizedPlayer
    player_b: NormalizedPlayer
    tournament_name: str | None = None
    tournament_key: str | None = None
    tour: str | None = None
    event_type: str | None = None
    surface: str | None = None
    best_of: int | None = None
    status: str
    set_scores: list[dict[str, Any]] | None = None
    winner_side: str | None = None  # "A" | "B" | None
    is_retirement: bool = False
    is_walkover: bool = False

    @field_validator("source_provider", "external_id", "status")
    @classmethod
    def _nonempty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must be non-empty")
        return cleaned

    @field_validator("scheduled_start_at")
    @classmethod
    def _require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("scheduled_start_at must be timezone-aware (UTC)")
        return value.astimezone(timezone.utc)

    @field_validator("tour")
    @classmethod
    def _tour(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if cleaned not in {"ATP", "WTA"}:
            raise ValueError("tour must be ATP or WTA")
        return cleaned

    @field_validator("winner_side")
    @classmethod
    def _winner_side(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if cleaned not in {"A", "B"}:
            raise ValueError("winner_side must be A or B")
        return cleaned

    @model_validator(mode="after")
    def _validate_players(self) -> NormalizedTennisMatch:
        if self.player_a.external_player_id == self.player_b.external_player_id:
            raise ValueError("player_a and player_b must differ")
        if self.player_a.source_provider != self.source_provider:
            raise ValueError("player_a provider must match match provider")
        if self.player_b.source_provider != self.source_provider:
            raise ValueError("player_b provider must match match provider")
        if self.best_of is not None and self.best_of not in (3, 5):
            raise ValueError("best_of must be 3 or 5")
        return self


class NormalizedRanking(BaseModel):
    """Point-in-time official ranking row."""

    model_config = ConfigDict(frozen=True)

    source_provider: str
    as_of_date: date
    tour: str
    player: NormalizedPlayer
    rank: int
    points: int | None = None

    @field_validator("source_provider")
    @classmethod
    def _nonempty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must be non-empty")
        return cleaned

    @field_validator("tour")
    @classmethod
    def _tour(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if cleaned not in {"ATP", "WTA"}:
            raise ValueError("tour must be ATP or WTA")
        return cleaned

    @field_validator("rank")
    @classmethod
    def _rank_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("rank must be >= 1")
        return value


class TennisIngestSummary(BaseModel):
    """Counts from a fetch → normalize → upsert run."""

    date_start: str | None = None
    date_stop: str | None = None
    seasons: list[int] = Field(default_factory=list)
    fixtures_fetched: int = 0
    matches_normalized: int = 0
    matches_upserted: int = 0
    players_upserted: int = 0
    aliases_upserted: int = 0
    rankings_upserted: int = 0
    skipped_ambiguous_players: int = 0
    dry_run: bool = False
    live_blocked: bool = False
    note: str | None = None


class TennisSlateIngestSummary(BaseModel):
    """Counts from Kalshi-first slate ingest (today's bettable players)."""

    kalshi_events: list[str] = Field(default_factory=list)
    player_names: list[str] = Field(default_factory=list)
    date_start: str | None = None
    date_stop: str | None = None
    live_matches_fetched: int = 0
    scheduled_matches_fetched: int = 0
    history_matches_fetched: int = 0
    fixtures_fetched: int = 0
    fixtures_kept: int = 0
    matches_upserted: int = 0
    players_upserted: int = 0
    aliases_upserted: int = 0
    skipped_ambiguous_players: int = 0
    dry_run: bool = False
    live_blocked: bool = False
    note: str | None = None
