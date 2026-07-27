"""Offline first-set-loss events for Stage 2 research (T7.5-2).

Builds labels from finished ``set_scores`` only. Not wired to board/execute
or live Kalshi. Walk-forward uses chronology on scheduled_start_at — never
shuffles matches.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Literal, Sequence

from tennis.backtest.metrics import MetricSummary, summarize
from tennis.features.builder import TennisMatchRecord
from tennis.models.base import match_player_a_won, validate_probability

Side = Literal["A", "B"]


@dataclass(frozen=True)
class SetLossEvent:
    """One completed set that a participant lost, with eventual match label."""

    match_id: str
    scheduled_start_at: datetime
    season: int
    set_index: int
    set_loser_side: Side
    set_loser_player_id: str
    set_winner_player_id: str
    games_a: int
    games_b: int
    set_loser_won_match: bool | None  # True if set-loser eventually won match
    is_first_set: bool

    def to_payload(self) -> dict[str, object]:
        return {
            "match_id": self.match_id,
            "scheduled_start_at": self.scheduled_start_at.isoformat(),
            "season": self.season,
            "set_index": self.set_index,
            "set_loser_side": self.set_loser_side,
            "set_loser_player_id": self.set_loser_player_id,
            "set_winner_player_id": self.set_winner_player_id,
            "games_a": self.games_a,
            "games_b": self.games_b,
            "set_loser_won_match": self.set_loser_won_match,
            "is_first_set": self.is_first_set,
        }


@dataclass(frozen=True)
class SetLossBaselineFold:
    key: str
    index: int
    train_events: int
    test_events: int
    empirical_comeback_rate: float
    metrics: MetricSummary


@dataclass(frozen=True)
class SetLossBaselineRun:
    """Walk-forward constant comeback-rate baseline (no market prices)."""

    fold_scheme: str
    folds: tuple[SetLossBaselineFold, ...]
    aggregate: MetricSummary
    notes: tuple[str, ...]

    def to_payload(self) -> dict[str, object]:
        return {
            "fold_scheme": self.fold_scheme,
            "folds": [
                {
                    "key": f.key,
                    "index": f.index,
                    "train_events": f.train_events,
                    "test_events": f.test_events,
                    "empirical_comeback_rate": f.empirical_comeback_rate,
                    "metrics": f.metrics.to_payload(),
                }
                for f in self.folds
            ],
            "aggregate": self.aggregate.to_payload(),
            "notes": list(self.notes),
        }


def set_winner_side(games_a: int, games_b: int) -> Side | None:
    """Return A/B if the set has a clear games winner; else None."""
    if games_a > games_b:
        return "A"
    if games_b > games_a:
        return "B"
    return None


def parse_completed_sets(
    set_scores: list[dict[str, object]] | None,
) -> list[tuple[int, int, int, Side]]:
    """Parse ``[{set, a, b}, ...]`` into (set_index, games_a, games_b, winner)."""
    if not set_scores:
        return []
    out: list[tuple[int, int, int, Side]] = []
    for row in set_scores:
        if not isinstance(row, dict):
            continue
        raw_idx = row.get("set")
        raw_a = row.get("a")
        raw_b = row.get("b")
        try:
            set_index = int(raw_idx) if raw_idx is not None else len(out) + 1
            games_a = int(raw_a)  # type: ignore[arg-type]
            games_b = int(raw_b)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        winner = set_winner_side(games_a, games_b)
        if winner is None:
            continue
        out.append((set_index, games_a, games_b, winner))
    return out


def first_set_loss_event(match: TennisMatchRecord) -> SetLossEvent | None:
    """Build the first-set-loss event for a finished clean match, if possible.

    Excludes retirements / walkovers and matches without a known match winner.
    Requires a decisive set 1 in ``set_scores``.
    """
    if not match.is_finished:
        return None
    if match.is_retirement or match.is_walkover:
        return None
    if match.winner_player_id is None:
        return None
    completed = parse_completed_sets(match.set_scores)
    if not completed:
        return None
    # Prefer explicit set==1; otherwise take chronological first decisive set.
    first = next((s for s in completed if s[0] == 1), completed[0])
    set_index, games_a, games_b, set_winner = first
    set_loser: Side = "B" if set_winner == "A" else "A"
    loser_id = match.player_a_id if set_loser == "A" else match.player_b_id
    winner_id = match.player_b_id if set_loser == "A" else match.player_a_id
    try:
        a_won = bool(match_player_a_won(match))
    except ValueError:
        return None
    set_loser_won = a_won if set_loser == "A" else (not a_won)
    return SetLossEvent(
        match_id=match.id,
        scheduled_start_at=match.scheduled_start_at,
        season=match.season,
        set_index=set_index,
        set_loser_side=set_loser,
        set_loser_player_id=loser_id,
        set_winner_player_id=winner_id,
        games_a=games_a,
        games_b=games_b,
        set_loser_won_match=set_loser_won,
        is_first_set=set_index == 1,
    )


def build_first_set_loss_dataset(
    matches: Iterable[TennisMatchRecord],
) -> list[SetLossEvent]:
    """Chronological first-set-loss events with known match outcomes."""
    events: list[SetLossEvent] = []
    for match in matches:
        event = first_set_loss_event(match)
        if event is None or event.set_loser_won_match is None:
            continue
        events.append(event)
    events.sort(key=lambda e: (e.scheduled_start_at, e.match_id))
    return events


def empirical_comeback_rate(events: Sequence[SetLossEvent]) -> float | None:
    """P(match win | lost the labeled set) on labeled events."""
    labeled = [e for e in events if e.set_loser_won_match is not None]
    if not labeled:
        return None
    wins = sum(1 for e in labeled if e.set_loser_won_match)
    return wins / len(labeled)


def walk_forward_comeback_baseline(
    events: Sequence[SetLossEvent],
    *,
    n_folds: int = 5,
    min_train: int = 30,
) -> SetLossBaselineRun | None:
    """Expanding walk-forward: predict prior empirical comeback rate on holdout.

    Target y = 1 if set-loser won the match. No Kalshi prices — offline only.
    Returns None when chronology cannot form at least one valid fold.
    """
    labeled = [
        e for e in events if e.set_loser_won_match is not None and e.is_first_set
    ]
    labeled = sorted(labeled, key=lambda e: (e.scheduled_start_at, e.match_id))
    notes: list[str] = [
        "Constant P(comeback | lost set 1) from strictly earlier events only.",
        "No Kalshi mid/next-snapshot comparison (mappings/snapshots empty or unused).",
        "Not production trading — research scaffold for T7.5-2.",
    ]
    n = len(labeled)
    if n < min_train + 1 or n_folds < 1:
        return None

    block = max(1, n // (n_folds + 1))
    folds: list[SetLossBaselineFold] = []
    all_y: list[float] = []
    all_p: list[float] = []

    for fold_i in range(n_folds):
        train_end = block * (fold_i + 1)
        test_end = block * (fold_i + 2)
        if fold_i == n_folds - 1:
            test_end = n
        train = labeled[:train_end]
        test = labeled[train_end:test_end]
        if len(train) < min_train or not test:
            continue
        rate = empirical_comeback_rate(train)
        if rate is None:
            continue
        p = validate_probability(rate)
        y_list = [1 if e.set_loser_won_match else 0 for e in test]
        p_list = [p] * len(test)
        metrics = summarize(p_list, y_list)
        folds.append(
            SetLossBaselineFold(
                key=f"wf-{fold_i}",
                index=fold_i,
                train_events=len(train),
                test_events=len(test),
                empirical_comeback_rate=float(rate),
                metrics=metrics,
            )
        )
        all_y.extend(y_list)
        all_p.extend(p_list)

    if not folds or not all_y:
        return None
    return SetLossBaselineRun(
        fold_scheme="within-history-expanding-set-loss",
        folds=tuple(folds),
        aggregate=summarize(all_p, all_y),
        notes=tuple(notes),
    )
