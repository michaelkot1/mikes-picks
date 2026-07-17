"""Deterministic chronological Elo state generation (not parameter tuning)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from features.builder import MatchRecord, _kickoff_batches


@dataclass(frozen=True)
class EloConfig:
    model_version: str = "elo-state-v1"
    initial_rating: float = 1500.0
    k_factor: float = 20.0
    home_advantage: float = 100.0


@dataclass(frozen=True)
class RatingState:
    team_id: str
    as_of_at: datetime
    model_version: str
    rating: float
    games_played: int
    source_match_id: str | None

    def to_record(self) -> dict[str, object]:
        return {
            "team_id": self.team_id,
            "as_of_at": _iso_utc(self.as_of_at),
            "model_version": self.model_version,
            "rating": self.rating,
            "state_payload": {"games_played": self.games_played},
            "source_match_id": self.source_match_id,
        }


def build_rating_states(
    matches: Iterable[MatchRecord],
    *,
    config: EloConfig = EloConfig(),
) -> list[RatingState]:
    """Emit pre-match states, then update all simultaneous matches as a batch."""
    ordered = sorted(matches, key=lambda match: (match.kickoff_at, match.id))
    ratings: dict[str, float] = {}
    games: dict[str, int] = {}
    last_source: dict[str, str] = {}
    states: list[RatingState] = []

    for kickoff, batch in _kickoff_batches(ordered):
        as_of_at = kickoff.astimezone(timezone.utc) - timedelta(microseconds=1)
        participants = sorted(
            {
                team_id
                for match in batch
                for team_id in (match.home_team_id, match.away_team_id)
            }
        )
        for team_id in participants:
            states.append(
                RatingState(
                    team_id=team_id,
                    as_of_at=as_of_at,
                    model_version=config.model_version,
                    rating=ratings.get(team_id, config.initial_rating),
                    games_played=games.get(team_id, 0),
                    source_match_id=last_source.get(team_id),
                )
            )

        # Calculate every delta against the same pre-batch snapshot.
        before = {
            team_id: ratings.get(team_id, config.initial_rating)
            for team_id in participants
        }
        deltas = {team_id: 0.0 for team_id in participants}
        increments = {team_id: 0 for team_id in participants}
        sources: dict[str, str] = {}
        for match in batch:
            if not match.is_finished:
                continue
            assert match.home_score is not None and match.away_score is not None
            home_expected = 1.0 / (
                1.0
                + 10.0
                ** (
                    (
                        before[match.away_team_id]
                        - before[match.home_team_id]
                        - config.home_advantage
                    )
                    / 400.0
                )
            )
            home_actual = (
                1.0
                if match.home_score > match.away_score
                else 0.5
                if match.home_score == match.away_score
                else 0.0
            )
            change = config.k_factor * (home_actual - home_expected)
            deltas[match.home_team_id] += change
            deltas[match.away_team_id] -= change
            increments[match.home_team_id] += 1
            increments[match.away_team_id] += 1
            sources[match.home_team_id] = match.id
            sources[match.away_team_id] = match.id

        for team_id in participants:
            if increments[team_id]:
                ratings[team_id] = before[team_id] + deltas[team_id]
                games[team_id] = games.get(team_id, 0) + increments[team_id]
                last_source[team_id] = sources[team_id]
    return states


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
