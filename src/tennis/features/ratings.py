"""Deterministic chronological career Elo state for tennis players (T2-4).

No home-court advantage (tennis has no home team in our schema). Simple fixed
K-factor for v1. Retirement / walkover matches do not update ratings
(``tennis.features.policy``). Pre-match state at T uses only matches before T.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from tennis.features.builder import TennisMatchRecord, _start_batches


@dataclass(frozen=True)
class EloConfig:
    model_version: str = "tennis-elo-career-v1"
    initial_rating: float = 1500.0
    k_factor: float = 32.0


@dataclass(frozen=True)
class RatingState:
    player_id: str
    as_of_at: datetime
    model_version: str
    rating: float
    games_played: int
    source_match_id: str | None

    def to_record(self) -> dict[str, object]:
        return {
            "player_id": self.player_id,
            "as_of_at": _iso_utc(self.as_of_at),
            "model_version": self.model_version,
            "rating": self.rating,
            "state_payload": {"games_played": self.games_played},
            "source_match_id": self.source_match_id,
        }


def build_rating_states(
    matches: Iterable[TennisMatchRecord],
    *,
    config: EloConfig = EloConfig(),
) -> list[RatingState]:
    """Emit pre-match states, then update all simultaneous matches as a batch."""
    ordered = sorted(
        matches, key=lambda match: (match.scheduled_start_at, match.id)
    )
    ratings: dict[str, float] = {}
    games: dict[str, int] = {}
    last_source: dict[str, str] = {}
    states: list[RatingState] = []

    for start_at, batch in _start_batches(ordered):
        as_of_at = start_at.astimezone(timezone.utc) - timedelta(microseconds=1)
        participants = sorted(
            {
                player_id
                for match in batch
                for player_id in (match.player_a_id, match.player_b_id)
            }
        )
        for player_id in participants:
            states.append(
                RatingState(
                    player_id=player_id,
                    as_of_at=as_of_at,
                    model_version=config.model_version,
                    rating=ratings.get(player_id, config.initial_rating),
                    games_played=games.get(player_id, 0),
                    source_match_id=last_source.get(player_id),
                )
            )

        before = {
            player_id: ratings.get(player_id, config.initial_rating)
            for player_id in participants
        }
        deltas = {player_id: 0.0 for player_id in participants}
        increments = {player_id: 0 for player_id in participants}
        sources: dict[str, str] = {}

        for match in batch:
            if not match.counts_for_strength:
                continue
            assert match.winner_player_id is not None
            a_expected = 1.0 / (
                1.0
                + 10.0
                ** ((before[match.player_b_id] - before[match.player_a_id]) / 400.0)
            )
            a_actual = 1.0 if match.winner_player_id == match.player_a_id else 0.0
            change = config.k_factor * (a_actual - a_expected)
            deltas[match.player_a_id] += change
            deltas[match.player_b_id] -= change
            increments[match.player_a_id] += 1
            increments[match.player_b_id] += 1
            sources[match.player_a_id] = match.id
            sources[match.player_b_id] = match.id

        for player_id in participants:
            if increments[player_id]:
                ratings[player_id] = before[player_id] + deltas[player_id]
                games[player_id] = games.get(player_id, 0) + increments[player_id]
                last_source[player_id] = sources[player_id]
    return states


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
