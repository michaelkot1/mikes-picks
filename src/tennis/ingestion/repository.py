"""Supabase persistence for tennis players, aliases, matches, and rankings."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from tennis.ingestion.models import (
    NormalizedPlayer,
    NormalizedRanking,
    NormalizedTennisMatch,
)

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
class TennisUpsertCounts:
    players: int = 0
    aliases: int = 0
    matches: int = 0
    rankings: int = 0
    skipped_ambiguous_players: int = 0


class TennisMatchRepository:
    """Upsert players/aliases before matches; never invent ambiguous mappings."""

    def __init__(self, client: SupabaseClient) -> None:
        self._client = client
        self._player_ids: dict[tuple[str, str], str] = {}

    def upsert_matches(
        self,
        matches: list[NormalizedTennisMatch],
        *,
        dry_run: bool = False,
    ) -> TennisUpsertCounts:
        counts = TennisUpsertCounts()
        if not matches:
            return counts

        for match in matches:
            player_a_id = self._resolve_player(
                match.player_a, counts=counts, dry_run=dry_run
            )
            player_b_id = self._resolve_player(
                match.player_b, counts=counts, dry_run=dry_run
            )
            if player_a_id is None or player_b_id is None:
                counts.skipped_ambiguous_players += 1
                logger.error(
                    "Skipping tennis match external_id=%s due to unresolved player",
                    match.external_id,
                )
                continue

            winner_id: str | None = None
            if match.winner_side == "A":
                winner_id = player_a_id
            elif match.winner_side == "B":
                winner_id = player_b_id

            row = {
                "source_provider": match.source_provider,
                "external_id": match.external_id,
                "season": match.season,
                "scheduled_start_at": _iso_utc(match.scheduled_start_at),
                "player_a_id": player_a_id,
                "player_b_id": player_b_id,
                "tournament_name": match.tournament_name,
                "tournament_key": match.tournament_key,
                "tour": match.tour,
                "event_type": match.event_type,
                "surface": match.surface,
                "best_of": match.best_of,
                "status": match.status,
                "set_scores": match.set_scores,
                "winner_player_id": winner_id,
                "is_retirement": match.is_retirement,
                "is_walkover": match.is_walkover,
                "updated_at": _iso_utc(datetime.now(timezone.utc)),
            }
            if dry_run:
                counts.matches += 1
                continue

            self._client.table("tennis_matches").upsert(
                row,
                on_conflict="source_provider,external_id",
            ).execute()
            counts.matches += 1

        return counts

    def upsert_rankings(
        self,
        rankings: list[NormalizedRanking],
        *,
        dry_run: bool = False,
    ) -> TennisUpsertCounts:
        counts = TennisUpsertCounts()
        for ranking in rankings:
            player_id = self._resolve_player(
                ranking.player, counts=counts, dry_run=dry_run
            )
            if player_id is None:
                counts.skipped_ambiguous_players += 1
                continue
            row = {
                "source_provider": ranking.source_provider,
                "as_of_date": ranking.as_of_date.isoformat(),
                "tour": ranking.tour,
                "player_id": player_id,
                "rank": ranking.rank,
                "points": ranking.points,
                "updated_at": _iso_utc(datetime.now(timezone.utc)),
            }
            if dry_run:
                counts.rankings += 1
                continue
            self._client.table("tennis_rankings").upsert(
                row,
                on_conflict="source_provider,as_of_date,tour,player_id",
            ).execute()
            counts.rankings += 1
        return counts

    def _resolve_player(
        self,
        player: NormalizedPlayer,
        *,
        counts: TennisUpsertCounts,
        dry_run: bool,
    ) -> str | None:
        cache_key = (player.source_provider, player.external_player_id)
        if cache_key in self._player_ids:
            return self._player_ids[cache_key]

        if dry_run:
            fake_id = f"dry-run-{player.source_provider}-{player.external_player_id}"
            self._player_ids[cache_key] = fake_id
            counts.players += 1
            counts.aliases += 1
            return fake_id

        existing = (
            self._client.table("tennis_player_aliases")
            .select("player_id,name")
            .eq("source_provider", player.source_provider)
            .eq("external_player_id", player.external_player_id)
            .execute()
        )
        rows = getattr(existing, "data", None) or []
        if rows:
            player_id = str(rows[0]["player_id"])
            if rows[0].get("name") != player.name:
                if self._alias_name_conflict(
                    provider=player.source_provider,
                    name=player.name,
                    external_player_id=player.external_player_id,
                ):
                    logger.error(
                        "Ambiguous tennis alias provider=%s name=%s "
                        "external_player_id=%s; skipping rename",
                        player.source_provider,
                        player.name,
                        player.external_player_id,
                    )
                    return None
                self._client.table("tennis_player_aliases").upsert(
                    {
                        "player_id": player_id,
                        "source_provider": player.source_provider,
                        "external_player_id": player.external_player_id,
                        "name": player.name,
                    },
                    on_conflict="source_provider,external_player_id",
                ).execute()
                counts.aliases += 1
            self._player_ids[cache_key] = player_id
            return player_id

        if self._alias_name_conflict(
            provider=player.source_provider,
            name=player.name,
            external_player_id=None,
        ):
            logger.error(
                "Ambiguous tennis player mapping provider=%s name=%s "
                "external_player_id=%s; refusing to invent mapping",
                player.source_provider,
                player.name,
                player.external_player_id,
            )
            return None

        created = (
            self._client.table("tennis_players")
            .insert(
                {
                    "canonical_name": player.name,
                    "tour": player.tour,
                    "country": player.country,
                    "updated_at": _iso_utc(datetime.now(timezone.utc)),
                }
            )
            .execute()
        )
        created_rows = getattr(created, "data", None) or []
        if not created_rows:
            raise RuntimeError("tennis_players insert returned no rows")
        player_id = str(created_rows[0]["id"])
        counts.players += 1

        self._client.table("tennis_player_aliases").upsert(
            {
                "player_id": player_id,
                "source_provider": player.source_provider,
                "external_player_id": player.external_player_id,
                "name": player.name,
            },
            on_conflict="source_provider,external_player_id",
        ).execute()
        counts.aliases += 1
        self._player_ids[cache_key] = player_id
        return player_id

    def _alias_name_conflict(
        self,
        *,
        provider: str,
        name: str,
        external_player_id: str | None,
    ) -> bool:
        result = (
            self._client.table("tennis_player_aliases")
            .select("external_player_id")
            .eq("source_provider", provider)
            .eq("name", name)
            .execute()
        )
        rows = getattr(result, "data", None) or []
        for row in rows:
            if external_player_id is None:
                return True
            if str(row.get("external_player_id")) != external_player_id:
                return True
        return False


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
