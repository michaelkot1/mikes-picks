"""Provider-neutral normalized ingestion models."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class NormalizedTeam(BaseModel):
    """A team identity as seen from a single provider."""

    model_config = ConfigDict(frozen=True)

    source_provider: str
    external_team_id: str
    name: str
    conference: str | None = None

    @field_validator("source_provider", "external_team_id", "name")
    @classmethod
    def _nonempty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must be non-empty")
        return cleaned


class NormalizedMatch(BaseModel):
    """A fixture ready for upsert into Supabase."""

    model_config = ConfigDict(frozen=True)

    source_provider: str
    external_id: str
    season: int
    kickoff_at: datetime
    home_team: NormalizedTeam
    away_team: NormalizedTeam
    venue: str | None = None
    status: str
    home_score: int | None = None
    away_score: int | None = None

    @field_validator("source_provider", "external_id", "status")
    @classmethod
    def _nonempty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must be non-empty")
        return cleaned

    @field_validator("kickoff_at")
    @classmethod
    def _require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("kickoff_at must be timezone-aware (UTC)")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def _validate_scores_and_teams(self) -> NormalizedMatch:
        if self.home_team.external_team_id == self.away_team.external_team_id:
            raise ValueError("home and away teams must differ")
        if (self.home_score is None) ^ (self.away_score is None):
            raise ValueError("home_score and away_score must both be set or both null")
        if self.home_score is not None and self.home_score < 0:
            raise ValueError("home_score must be >= 0")
        if self.away_score is not None and self.away_score < 0:
            raise ValueError("away_score must be >= 0")
        if self.home_team.source_provider != self.source_provider:
            raise ValueError("home team provider must match match provider")
        if self.away_team.source_provider != self.source_provider:
            raise ValueError("away team provider must match match provider")
        return self


class IngestSummary(BaseModel):
    """Counts from a fetch → normalize → upsert run."""

    seasons: list[int] = Field(default_factory=list)
    fixtures_fetched: int = 0
    matches_normalized: int = 0
    teams_upserted: int = 0
    aliases_upserted: int = 0
    matches_upserted: int = 0
    dry_run: bool = False
    skipped_ambiguous_teams: int = 0
