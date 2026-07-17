"""Pure, chronological pre-game feature computation.

Every input below is knowable before kickoff because it is derived only from
finished matches whose kickoff is strictly earlier than the row's ``as_of_at``:

* rest: elapsed time since the team's previous match;
* recent form: points and goals from a fixed trailing match window;
* venue splits: trailing home-only or away-only points;
* head-to-head: trailing meetings from each target team's perspective;
* season phase: prior same-season matches divided by the configured schedule.

The definition is versioned so changing a window or formula creates new rows
instead of silently changing an existing feature set.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

FINISHED_STATUSES = frozenset(
    {"FT", "AET", "PEN", "FINISHED", "PENALTIES"}
)


@dataclass(frozen=True)
class MatchRecord:
    id: str
    season: int
    kickoff_at: datetime
    home_team_id: str
    away_team_id: str
    status: str
    home_score: int | None = None
    away_score: int | None = None

    @property
    def is_finished(self) -> bool:
        return (
            self.status.upper() in FINISHED_STATUSES
            and self.home_score is not None
            and self.away_score is not None
        )


@dataclass(frozen=True)
class FeatureConfig:
    version: str = "pregame-v1"
    form_window: int = 5
    venue_window: int = 5
    head_to_head_window: int = 5
    regular_season_matches: int = 34


@dataclass(frozen=True)
class FeatureRow:
    match_id: str
    feature_set_version: str
    as_of_at: datetime
    generated_at: datetime
    max_source_kickoff_at: datetime | None
    home_rest_days: float | None
    away_rest_days: float | None
    home_recent_points_per_game: float
    away_recent_points_per_game: float
    home_recent_goals_for_per_game: float
    away_recent_goals_for_per_game: float
    home_recent_goals_against_per_game: float
    away_recent_goals_against_per_game: float
    home_home_points_per_game: float
    away_away_points_per_game: float
    home_h2h_points_per_game: float
    away_h2h_points_per_game: float
    home_season_phase: float
    away_season_phase: float

    def to_record(self) -> dict[str, object]:
        row = asdict(self)
        for key in ("as_of_at", "generated_at", "max_source_kickoff_at"):
            value = row[key]
            row[key] = _iso_utc(value) if isinstance(value, datetime) else None
        return row


def build_features(
    matches: Iterable[MatchRecord],
    *,
    config: FeatureConfig = FeatureConfig(),
    generated_at: datetime | None = None,
) -> list[FeatureRow]:
    """Build one deterministic pre-game row per match in kickoff order."""
    generated = _as_utc(generated_at or datetime.now(timezone.utc))
    ordered = sorted(matches, key=lambda match: (match.kickoff_at, match.id))
    rows: list[FeatureRow] = []
    finished_history: list[MatchRecord] = []

    for kickoff_at, batch in _kickoff_batches(ordered):
        as_of_at = _as_utc(kickoff_at) - timedelta(microseconds=1)
        eligible = [
            match
            for match in finished_history
            if _as_utc(match.kickoff_at) < as_of_at
        ]
        for target in batch:
            rows.append(
                _build_row(
                    target,
                    eligible,
                    config=config,
                    as_of_at=as_of_at,
                    generated_at=generated,
                )
            )
        # Batch updates occur only after every simultaneous pre-match row emits.
        finished_history.extend(match for match in batch if match.is_finished)
    return rows


def _build_row(
    target: MatchRecord,
    history: list[MatchRecord],
    *,
    config: FeatureConfig,
    as_of_at: datetime,
    generated_at: datetime,
) -> FeatureRow:
    home_history = _team_matches(history, target.home_team_id)
    away_history = _team_matches(history, target.away_team_id)
    home_form = _form(home_history[-config.form_window :], target.home_team_id)
    away_form = _form(away_history[-config.form_window :], target.away_team_id)
    home_venue = [
        match for match in history if match.home_team_id == target.home_team_id
    ][-config.venue_window :]
    away_venue = [
        match for match in history if match.away_team_id == target.away_team_id
    ][-config.venue_window :]
    meetings = [
        match
        for match in history
        if {match.home_team_id, match.away_team_id}
        == {target.home_team_id, target.away_team_id}
    ][-config.head_to_head_window :]
    sources = home_history + away_history

    return FeatureRow(
        match_id=target.id,
        feature_set_version=config.version,
        as_of_at=as_of_at,
        generated_at=generated_at,
        max_source_kickoff_at=max(
            (_as_utc(match.kickoff_at) for match in sources),
            default=None,
        ),
        home_rest_days=_rest_days(home_history, as_of_at),
        away_rest_days=_rest_days(away_history, as_of_at),
        home_recent_points_per_game=home_form[0],
        away_recent_points_per_game=away_form[0],
        home_recent_goals_for_per_game=home_form[1],
        away_recent_goals_for_per_game=away_form[1],
        home_recent_goals_against_per_game=home_form[2],
        away_recent_goals_against_per_game=away_form[2],
        home_home_points_per_game=_form(home_venue, target.home_team_id)[0],
        away_away_points_per_game=_form(away_venue, target.away_team_id)[0],
        home_h2h_points_per_game=_form(meetings, target.home_team_id)[0],
        away_h2h_points_per_game=_form(meetings, target.away_team_id)[0],
        home_season_phase=_season_phase(
            home_history, target.home_team_id, target.season, config
        ),
        away_season_phase=_season_phase(
            away_history, target.away_team_id, target.season, config
        ),
    )


def _team_matches(history: list[MatchRecord], team_id: str) -> list[MatchRecord]:
    return [
        match
        for match in history
        if team_id in (match.home_team_id, match.away_team_id)
    ]


def _form(matches: list[MatchRecord], team_id: str) -> tuple[float, float, float]:
    if not matches:
        return (0.0, 0.0, 0.0)
    points = goals_for = goals_against = 0
    for match in matches:
        assert match.home_score is not None and match.away_score is not None
        is_home = match.home_team_id == team_id
        scored = match.home_score if is_home else match.away_score
        conceded = match.away_score if is_home else match.home_score
        goals_for += scored
        goals_against += conceded
        points += 3 if scored > conceded else 1 if scored == conceded else 0
    count = len(matches)
    return (points / count, goals_for / count, goals_against / count)


def _rest_days(matches: list[MatchRecord], as_of_at: datetime) -> float | None:
    if not matches:
        return None
    elapsed = as_of_at - _as_utc(matches[-1].kickoff_at)
    return elapsed.total_seconds() / 86_400


def _season_phase(
    matches: list[MatchRecord],
    team_id: str,
    season: int,
    config: FeatureConfig,
) -> float:
    prior = sum(
        1
        for match in matches
        if match.season == season
        and team_id in (match.home_team_id, match.away_team_id)
    )
    return min(prior / config.regular_season_matches, 1.0)


def _kickoff_batches(
    matches: list[MatchRecord],
) -> Iterable[tuple[datetime, list[MatchRecord]]]:
    index = 0
    while index < len(matches):
        kickoff = _as_utc(matches[index].kickoff_at)
        batch: list[MatchRecord] = []
        while index < len(matches) and _as_utc(matches[index].kickoff_at) == kickoff:
            batch.append(matches[index])
            index += 1
        yield kickoff, batch


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return _as_utc(value).isoformat().replace("+00:00", "Z")
