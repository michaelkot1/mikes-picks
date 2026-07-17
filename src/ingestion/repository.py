"""Supabase persistence for normalized teams, aliases, and matches."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from ingestion.models import NormalizedMatch, NormalizedTeam

logger = logging.getLogger(__name__)


class SupabaseTable(Protocol):
    def select(self, *args: Any, **kwargs: Any) -> Any: ...
    def upsert(self, *args: Any, **kwargs: Any) -> Any: ...
    def insert(self, *args: Any, **kwargs: Any) -> Any: ...
    def eq(self, *args: Any, **kwargs: Any) -> Any: ...
    def execute(self) -> Any: ...


class SupabaseClient(Protocol):
    def table(self, name: str) -> SupabaseTable: ...


@dataclass
class UpsertCounts:
    teams: int = 0
    aliases: int = 0
    matches: int = 0
    skipped_ambiguous_teams: int = 0


class MatchRepository:
    """Upsert teams/aliases before matches; never invent ambiguous mappings."""

    def __init__(self, client: SupabaseClient) -> None:
        self._client = client
        # Cache: (provider, external_team_id) -> team uuid
        self._team_ids: dict[tuple[str, str], str] = {}

    def upsert_matches(
        self,
        matches: list[NormalizedMatch],
        *,
        dry_run: bool = False,
    ) -> UpsertCounts:
        counts = UpsertCounts()
        if not matches:
            return counts

        for match in matches:
            home_id = self._resolve_team(match.home_team, counts=counts, dry_run=dry_run)
            away_id = self._resolve_team(match.away_team, counts=counts, dry_run=dry_run)
            if home_id is None or away_id is None:
                counts.skipped_ambiguous_teams += 1
                logger.error(
                    "Skipping match external_id=%s due to unresolved team mapping",
                    match.external_id,
                )
                continue

            row = {
                "source_provider": match.source_provider,
                "external_id": match.external_id,
                "season": match.season,
                "kickoff_at": _iso_utc(match.kickoff_at),
                "home_team_id": home_id,
                "away_team_id": away_id,
                "venue": match.venue,
                "status": match.status,
                "home_score": match.home_score,
                "away_score": match.away_score,
                "updated_at": _iso_utc(datetime.now(timezone.utc)),
            }
            if dry_run:
                counts.matches += 1
                continue

            self._client.table("matches").upsert(
                row,
                on_conflict="source_provider,external_id",
            ).execute()
            counts.matches += 1

        return counts

    def _resolve_team(
        self,
        team: NormalizedTeam,
        *,
        counts: UpsertCounts,
        dry_run: bool,
    ) -> str | None:
        cache_key = (team.source_provider, team.external_team_id)
        if cache_key in self._team_ids:
            return self._team_ids[cache_key]

        if dry_run:
            fake_id = f"dry-run-{team.source_provider}-{team.external_team_id}"
            self._team_ids[cache_key] = fake_id
            counts.teams += 1
            counts.aliases += 1
            return fake_id

        existing = (
            self._client.table("team_aliases")
            .select("team_id,name")
            .eq("source_provider", team.source_provider)
            .eq("external_team_id", team.external_team_id)
            .execute()
        )
        rows = getattr(existing, "data", None) or []
        if rows:
            team_id = str(rows[0]["team_id"])
            # Refresh alias display name if the provider renamed the club.
            if rows[0].get("name") != team.name:
                conflict = self._alias_name_conflict(
                    provider=team.source_provider,
                    name=team.name,
                    external_team_id=team.external_team_id,
                )
                if conflict:
                    logger.error(
                        "Ambiguous team alias provider=%s name=%s "
                        "external_team_id=%s conflicts with another team; skipping rename",
                        team.source_provider,
                        team.name,
                        team.external_team_id,
                    )
                    return None
                self._client.table("team_aliases").upsert(
                    {
                        "team_id": team_id,
                        "source_provider": team.source_provider,
                        "external_team_id": team.external_team_id,
                        "name": team.name,
                    },
                    on_conflict="source_provider,external_team_id",
                ).execute()
                counts.aliases += 1
            self._team_ids[cache_key] = team_id
            return team_id

        # Never attach an external id to an existing team by name alone.
        name_conflict = self._alias_name_conflict(
            provider=team.source_provider,
            name=team.name,
            external_team_id=None,
        )
        if name_conflict:
            logger.error(
                "Ambiguous team mapping provider=%s name=%s "
                "external_team_id=%s already used by another alias; refusing to invent mapping",
                team.source_provider,
                team.name,
                team.external_team_id,
            )
            return None

        created = (
            self._client.table("teams")
            .insert(
                {
                    "canonical_name": team.name,
                    "conference": team.conference,
                    "updated_at": _iso_utc(datetime.now(timezone.utc)),
                }
            )
            .execute()
        )
        created_rows = getattr(created, "data", None) or []
        if not created_rows:
            raise RuntimeError("team insert returned no rows")
        team_id = str(created_rows[0]["id"])
        counts.teams += 1

        self._client.table("team_aliases").upsert(
            {
                "team_id": team_id,
                "source_provider": team.source_provider,
                "external_team_id": team.external_team_id,
                "name": team.name,
            },
            on_conflict="source_provider,external_team_id",
        ).execute()
        counts.aliases += 1
        self._team_ids[cache_key] = team_id
        return team_id

    def _alias_name_conflict(
        self,
        *,
        provider: str,
        name: str,
        external_team_id: str | None,
    ) -> bool:
        result = (
            self._client.table("team_aliases")
            .select("external_team_id")
            .eq("source_provider", provider)
            .eq("name", name)
            .execute()
        )
        rows = getattr(result, "data", None) or []
        if not rows:
            return False
        if external_team_id is None:
            return True
        return any(str(row["external_team_id"]) != external_team_id for row in rows)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
