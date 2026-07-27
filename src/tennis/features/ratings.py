"""Deterministic chronological Elo / surface Elo / WElo state (T2-4, T3-4, T3-5).

No home-court advantage. Retirement / walkover matches do not update ratings
(``tennis.features.policy``). Pre-match state at T uses only matches before T.
Simultaneous matches update from a shared pre-batch snapshot.

* Career Elo — ``tennis-elo-career-v1`` (default).
* Surface Elo — ``tennis-elo-surface-v1``; ratings stratified by normalized
  surface (hard / clay / grass / carpet / unknown).
* WElo — ``tennis-welo-v1``; scoreline-weighted actual from clean
  ``set_scores`` (sets won / sets played); binary fallback when scores
  missing on an otherwise eligible match.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from tennis.features.builder import TennisMatchRecord, _start_batches

CAREER_MODEL_VERSION = "tennis-elo-career-v1"
SURFACE_MODEL_VERSION = "tennis-elo-surface-v1"
WELO_MODEL_VERSION = "tennis-welo-v1"

KNOWN_SURFACES = frozenset({"hard", "clay", "grass", "carpet"})


@dataclass(frozen=True)
class EloConfig:
    model_version: str = CAREER_MODEL_VERSION
    initial_rating: float = 1500.0
    k_factor: float = 32.0
    by_surface: bool = False
    scoreline_weighted: bool = False

    @classmethod
    def career(cls, *, k_factor: float = 32.0) -> EloConfig:
        return cls(
            model_version=CAREER_MODEL_VERSION,
            k_factor=k_factor,
            by_surface=False,
            scoreline_weighted=False,
        )

    @classmethod
    def surface(cls, *, k_factor: float = 32.0) -> EloConfig:
        return cls(
            model_version=SURFACE_MODEL_VERSION,
            k_factor=k_factor,
            by_surface=True,
            scoreline_weighted=False,
        )

    @classmethod
    def welo(cls, *, k_factor: float = 32.0) -> EloConfig:
        return cls(
            model_version=WELO_MODEL_VERSION,
            k_factor=k_factor,
            by_surface=False,
            scoreline_weighted=True,
        )


@dataclass(frozen=True)
class RatingState:
    player_id: str
    as_of_at: datetime
    model_version: str
    rating: float
    games_played: int
    source_match_id: str | None
    surface: str | None = None

    def to_record(self) -> dict[str, object]:
        payload: dict[str, object] = {"games_played": self.games_played}
        if self.surface is not None:
            payload["surface"] = self.surface
        return {
            "player_id": self.player_id,
            "as_of_at": _iso_utc(self.as_of_at),
            "model_version": self.model_version,
            "rating": self.rating,
            "state_payload": payload,
            "source_match_id": self.source_match_id,
        }


def normalize_surface(surface: str | None) -> str:
    if surface is None:
        return "unknown"
    key = surface.strip().lower()
    if key in KNOWN_SURFACES:
        return key
    if "clay" in key:
        return "clay"
    if "grass" in key:
        return "grass"
    if "hard" in key or "indoor" in key:
        return "hard"
    if "carpet" in key:
        return "carpet"
    return "unknown"


def scoreline_actual_a(match: TennisMatchRecord) -> float | None:
    """Sets-won fraction for player A from clean set_scores; None if unusable."""
    if not match.set_scores:
        return None
    a_sets = 0
    b_sets = 0
    for set_row in match.set_scores:
        a_games = _optional_int(set_row.get("a"))
        b_games = _optional_int(set_row.get("b"))
        if a_games is None or b_games is None:
            continue
        if a_games > b_games:
            a_sets += 1
        elif b_games > a_games:
            b_sets += 1
    total = a_sets + b_sets
    if total == 0:
        return None
    return a_sets / total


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
        participant_keys = _participant_keys(batch, config)
        for key in sorted(participant_keys):
            player_id, surface = _split_key(key, config)
            states.append(
                RatingState(
                    player_id=player_id,
                    as_of_at=as_of_at,
                    model_version=config.model_version,
                    rating=ratings.get(key, config.initial_rating),
                    games_played=games.get(key, 0),
                    source_match_id=last_source.get(key),
                    surface=surface if config.by_surface else None,
                )
            )

        before = {
            key: ratings.get(key, config.initial_rating) for key in participant_keys
        }
        deltas = {key: 0.0 for key in participant_keys}
        increments = {key: 0 for key in participant_keys}
        sources: dict[str, str] = {}

        for match in batch:
            if not match.counts_for_strength:
                continue
            assert match.winner_player_id is not None
            a_key = _rating_key(match.player_a_id, match.surface, config)
            b_key = _rating_key(match.player_b_id, match.surface, config)
            a_expected = 1.0 / (
                1.0 + 10.0 ** ((before[b_key] - before[a_key]) / 400.0)
            )
            a_actual = _actual_a(match, config)
            change = config.k_factor * (a_actual - a_expected)
            deltas[a_key] += change
            deltas[b_key] -= change
            increments[a_key] += 1
            increments[b_key] += 1
            sources[a_key] = match.id
            sources[b_key] = match.id

        for key in participant_keys:
            if increments[key]:
                ratings[key] = before[key] + deltas[key]
                games[key] = games.get(key, 0) + increments[key]
                last_source[key] = sources[key]
    return states


def elo_win_probability(rating_a: float, rating_b: float) -> float:
    return 1.0 / (1.0 + 10.0 ** ((rating_b - rating_a) / 400.0))


def _actual_a(match: TennisMatchRecord, config: EloConfig) -> float:
    if config.scoreline_weighted:
        weighted = scoreline_actual_a(match)
        if weighted is not None:
            return weighted
    return 1.0 if match.winner_player_id == match.player_a_id else 0.0


def _participant_keys(
    batch: list[TennisMatchRecord], config: EloConfig
) -> set[str]:
    keys: set[str] = set()
    for match in batch:
        keys.add(_rating_key(match.player_a_id, match.surface, config))
        keys.add(_rating_key(match.player_b_id, match.surface, config))
    return keys


def _rating_key(
    player_id: str, surface: str | None, config: EloConfig
) -> str:
    if not config.by_surface:
        return player_id
    return f"{player_id}|{normalize_surface(surface)}"


def _split_key(key: str, config: EloConfig) -> tuple[str, str | None]:
    if not config.by_surface:
        return key, None
    player_id, surface = key.split("|", 1)
    return player_id, surface


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
