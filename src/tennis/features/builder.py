"""Pure, chronological pre-match tennis feature computation (T2-2).

Every input below is knowable before match start because it is derived only
from finished prior matches whose ``scheduled_start_at`` is strictly earlier
than the row's ``as_of_at`` (``scheduled_start_at - 1µs``), plus rankings
whose snapshot was captured strictly before kickoff (see
``ranking_known_before``):

* ranking gap: latest official rank per player known before kickoff (null OK);
* surface: scheduled surface of the target match;
* H2H: prior clean meetings between the two players;
* recent form: trailing clean wins / matches;
* rest: days since each player's previous match start (includes retired W/O);
* set-win rates: sets won / sets played from prior clean ``set_scores``.

Retirement / walkover matches are excluded from form, H2H, and set-win
denominators (see ``tennis.features.policy``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from tennis.features.policy import (
    counts_for_form_and_elo,
    is_finished_status,
)


@dataclass(frozen=True)
class TennisMatchRecord:
    id: str
    season: int
    scheduled_start_at: datetime
    player_a_id: str
    player_b_id: str
    status: str
    surface: str | None = None
    set_scores: list[dict[str, Any]] | None = None
    winner_player_id: str | None = None
    is_retirement: bool = False
    is_walkover: bool = False
    # 3 or 5 when the provider reported a format; None when unknown.
    best_of: int | None = None

    @property
    def counts_for_strength(self) -> bool:
        return counts_for_form_and_elo(
            status=self.status,
            is_retirement=self.is_retirement,
            is_walkover=self.is_walkover,
            winner_player_id=self.winner_player_id,
        )

    @property
    def is_finished(self) -> bool:
        return is_finished_status(self.status)


@dataclass(frozen=True)
class RankingRecord:
    player_id: str
    as_of_date: date
    tour: str
    rank: int
    points: int | None = None
    captured_at: datetime | None = None


def ranking_known_before(row: RankingRecord, kickoff_at: datetime) -> bool:
    """Whether one ranking row was knowable before ``kickoff_at``.

    ``captured_at`` is when ingestion wrote the row's current values, so a
    snapshot taken earlier the same day is legitimately available to a later
    kickoff. Without a capture instant we cannot prove the snapshot predates
    the match, so fall back to the strict calendar rule.
    """
    kickoff = _as_utc(kickoff_at)
    if row.captured_at is not None:
        return _as_utc(row.captured_at) < kickoff
    return row.as_of_date < kickoff.date()


@dataclass(frozen=True)
class FeatureConfig:
    version: str = "tennis-prematch-v1"
    form_window: int = 5
    head_to_head_window: int = 10
    set_rate_window: int = 10


@dataclass(frozen=True)
class FeatureRow:
    match_id: str
    feature_set_version: str
    as_of_at: datetime
    generated_at: datetime
    max_source_start_at: datetime | None
    surface: str | None
    player_a_rank: int | None
    player_b_rank: int | None
    ranking_gap: int | None
    player_a_rest_days: float | None
    player_b_rest_days: float | None
    player_a_recent_win_rate: float
    player_b_recent_win_rate: float
    player_a_h2h_wins: float
    player_b_h2h_wins: float
    player_a_h2h_win_rate: float
    player_b_h2h_win_rate: float
    player_a_set_win_rate: float
    player_b_set_win_rate: float

    def to_record(self) -> dict[str, object]:
        row = asdict(self)
        for key in ("as_of_at", "generated_at", "max_source_start_at"):
            value = row[key]
            row[key] = _iso_utc(value) if isinstance(value, datetime) else None
        return row


def build_features(
    matches: Iterable[TennisMatchRecord],
    rankings: Iterable[RankingRecord] = (),
    *,
    config: FeatureConfig = FeatureConfig(),
    generated_at: datetime | None = None,
) -> list[FeatureRow]:
    """Build one deterministic pre-match row per match in start-time order."""
    generated = _as_utc(generated_at or datetime.now(timezone.utc))
    ordered = sorted(
        matches, key=lambda match: (_as_utc(match.scheduled_start_at), match.id)
    )
    ranking_index = _index_rankings(rankings)
    rows: list[FeatureRow] = []
    finished_history: list[TennisMatchRecord] = []

    for start_at, batch in _start_batches(ordered):
        as_of_at = _as_utc(start_at) - timedelta(microseconds=1)
        eligible = [
            match
            for match in finished_history
            if _as_utc(match.scheduled_start_at) < as_of_at
        ]
        for target in batch:
            rows.append(
                _build_row(
                    target,
                    eligible,
                    ranking_index=ranking_index,
                    config=config,
                    as_of_at=as_of_at,
                    generated_at=generated,
                )
            )
        finished_history.extend(match for match in batch if match.is_finished)
    return rows


def _build_row(
    target: TennisMatchRecord,
    history: list[TennisMatchRecord],
    *,
    ranking_index: Mapping[str, list[RankingRecord]],
    config: FeatureConfig,
    as_of_at: datetime,
    generated_at: datetime,
) -> FeatureRow:
    strength_history = [m for m in history if m.counts_for_strength]
    a_history = _player_matches(strength_history, target.player_a_id)
    b_history = _player_matches(strength_history, target.player_b_id)
    # Rest uses any finished prior appearance (including retired / walkover).
    a_any = _player_matches(history, target.player_a_id)
    b_any = _player_matches(history, target.player_b_id)

    a_form = a_history[-config.form_window :]
    b_form = b_history[-config.form_window :]
    meetings = [
        match
        for match in strength_history
        if {match.player_a_id, match.player_b_id}
        == {target.player_a_id, target.player_b_id}
    ][-config.head_to_head_window :]

    a_rank = _latest_rank(
        ranking_index.get(target.player_a_id, []),
        kickoff_at=target.scheduled_start_at,
    )
    b_rank = _latest_rank(
        ranking_index.get(target.player_b_id, []),
        kickoff_at=target.scheduled_start_at,
    )
    ranking_gap = (
        None if a_rank is None or b_rank is None else a_rank - b_rank
    )

    a_h2h_wins, b_h2h_wins, a_h2h_rate, b_h2h_rate = _h2h(
        meetings, target.player_a_id, target.player_b_id
    )
    # Include any finished prior starts that inform rest or strength features.
    sources = a_any + b_any

    return FeatureRow(
        match_id=target.id,
        feature_set_version=config.version,
        as_of_at=as_of_at,
        generated_at=generated_at,
        max_source_start_at=max(
            (_as_utc(match.scheduled_start_at) for match in sources),
            default=None,
        ),
        surface=target.surface,
        player_a_rank=a_rank,
        player_b_rank=b_rank,
        ranking_gap=ranking_gap,
        player_a_rest_days=_rest_days(a_any, as_of_at),
        player_b_rest_days=_rest_days(b_any, as_of_at),
        player_a_recent_win_rate=_win_rate(a_form, target.player_a_id),
        player_b_recent_win_rate=_win_rate(b_form, target.player_b_id),
        player_a_h2h_wins=float(a_h2h_wins),
        player_b_h2h_wins=float(b_h2h_wins),
        player_a_h2h_win_rate=a_h2h_rate,
        player_b_h2h_win_rate=b_h2h_rate,
        player_a_set_win_rate=_set_win_rate(
            a_history[-config.set_rate_window :], target.player_a_id
        ),
        player_b_set_win_rate=_set_win_rate(
            b_history[-config.set_rate_window :], target.player_b_id
        ),
    )


def _player_matches(
    history: list[TennisMatchRecord], player_id: str
) -> list[TennisMatchRecord]:
    return [
        match
        for match in history
        if player_id in (match.player_a_id, match.player_b_id)
    ]


def _win_rate(matches: list[TennisMatchRecord], player_id: str) -> float:
    if not matches:
        return 0.0
    wins = sum(1 for match in matches if match.winner_player_id == player_id)
    return wins / len(matches)


def _h2h(
    meetings: list[TennisMatchRecord],
    player_a_id: str,
    player_b_id: str,
) -> tuple[int, int, float, float]:
    if not meetings:
        return 0, 0, 0.0, 0.0
    a_wins = sum(1 for m in meetings if m.winner_player_id == player_a_id)
    b_wins = sum(1 for m in meetings if m.winner_player_id == player_b_id)
    total = len(meetings)
    return a_wins, b_wins, a_wins / total, b_wins / total


def _set_win_rate(matches: list[TennisMatchRecord], player_id: str) -> float:
    sets_won = 0
    sets_played = 0
    for match in matches:
        if not match.set_scores:
            continue
        for set_row in match.set_scores:
            a_games = _optional_int(set_row.get("a"))
            b_games = _optional_int(set_row.get("b"))
            if a_games is None or b_games is None:
                continue
            sets_played += 1
            a_won = a_games > b_games
            if match.player_a_id == player_id:
                sets_won += int(a_won)
            elif match.player_b_id == player_id:
                sets_won += int(not a_won)
    if sets_played == 0:
        return 0.0
    return sets_won / sets_played


def _rest_days(
    matches: list[TennisMatchRecord], as_of_at: datetime
) -> float | None:
    if not matches:
        return None
    elapsed = as_of_at - _as_utc(matches[-1].scheduled_start_at)
    return elapsed.total_seconds() / 86_400


def _index_rankings(
    rankings: Iterable[RankingRecord],
) -> dict[str, list[RankingRecord]]:
    indexed: dict[str, list[RankingRecord]] = {}
    for row in rankings:
        indexed.setdefault(row.player_id, []).append(row)
    for player_id, rows in indexed.items():
        indexed[player_id] = sorted(
            rows, key=lambda r: (r.as_of_date, r.rank)
        )
    return indexed


def _latest_rank(rows: list[RankingRecord], *, kickoff_at: datetime) -> int | None:
    eligible = [row for row in rows if ranking_known_before(row, kickoff_at)]
    if not eligible:
        return None
    return eligible[-1].rank


def _start_batches(
    matches: list[TennisMatchRecord],
) -> Iterable[tuple[datetime, list[TennisMatchRecord]]]:
    index = 0
    while index < len(matches):
        start = _as_utc(matches[index].scheduled_start_at)
        batch: list[TennisMatchRecord] = []
        while (
            index < len(matches)
            and _as_utc(matches[index].scheduled_start_at) == start
        ):
            batch.append(matches[index])
            index += 1
        yield start, batch


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return _as_utc(value).isoformat().replace("+00:00", "Z")


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
