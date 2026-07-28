"""Best-of-3 set-score distribution models for tennis (T9-F11).

Modeling judgment, stated up front:

* **Prediction target** — a multiclass scoreline distribution over
  ``2-0 / 2-1 / 1-2 / 0-2`` (from player A's perspective), plus a per-set
  win probability and an expected total-games number. This is *not* the
  binary match winner every other model in ``tennis.models`` predicts.
* **Data regime** — sparse. LiveTennis history starts around 2026-04 and
  only a subset of finished matches carry parseable ``set_scores``;
  retirements and walkovers are excluded outright.
* **Decision use case** — analysis / diagnostics plus blind-test metrics.
  Kalshi has no primary per-set tennis market today, so nothing here is a
  tradeable edge claim in v1.
* **Model choice (and why the simple one)** — per ``AGENTS.md``, when two
  approaches are close prefer the simpler, interpretable one. The baseline
  takes the existing career-Elo match probability ``P``, inverts it into a
  constant per-set probability ``s`` under conditional independence
  (``P = s²(3 - 2s)`` for best-of-3), and then splits each side's win mass
  between straight sets and a deciding set using the empirical
  straight-sets frequency observed in history. Conditioning that way keeps
  the match-winner marginal exactly equal to ``P``, so the set-score layer
  can never degrade the match-level calibration we already measure.

Only best-of-3 is modelled. Best-of-5 matches are skipped with an explicit
reason rather than silently scored with the wrong scoreline space.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol, Sequence, runtime_checkable

from tennis.backtest.set_loss import parse_completed_sets
from tennis.features.builder import TennisMatchRecord
from tennis.models.base import validate_probability
from tennis.models.elo import CareerEloModel

SET_SCORE_MODEL_VERSION = "tennis-setscore-elo-v1"

#: Scoreline classes in a fixed order (player A's sets first).
SCORELINES: tuple[str, ...] = ("2-0", "2-1", "1-2", "0-2")

#: Fallback games-per-set when history has none (roughly a 6-4 / 7-5 set).
DEFAULT_GAMES_PER_SET = 9.5

#: Pseudo-count controlling how fast the empirical straight-sets rate
#: overrides the conditional-independence split.
STRAIGHT_RATE_PRIOR_STRENGTH = 50.0

#: Keep the conditional straight/deciding split away from certainty.
_MIN_CONDITIONAL_STRAIGHT = 0.05
_MAX_CONDITIONAL_STRAIGHT = 0.95

SKIP_UNSUPPORTED_BEST_OF = "unsupported_best_of"
SKIP_INSUFFICIENT_HISTORY = "insufficient_history"


@dataclass(frozen=True)
class SetScorePrediction:
    """A best-of-3 scoreline distribution for one match."""

    match_id: str
    model_version: str
    best_of: int
    p_match_a: float
    #: Per-set P(player A wins the set). Constant across sets under the
    #: conditional-independence assumption; one entry per possible set.
    p_set_a_wins: tuple[float, ...]
    #: Maps every entry of ``SCORELINES`` to a probability; sums to 1.
    scoreline_probabilities: dict[str, float]
    expected_sets: float
    expected_total_games: float

    @property
    def p_set_a(self) -> float:
        return self.p_set_a_wins[0]

    def most_likely_scoreline(self) -> str:
        return max(SCORELINES, key=lambda key: self.scoreline_probabilities[key])

    def probability_of(self, scoreline: str) -> float:
        return self.scoreline_probabilities[scoreline]

    def to_payload(self) -> dict[str, object]:
        return {
            "match_id": self.match_id,
            "model_version": self.model_version,
            "best_of": self.best_of,
            "p_match_a": self.p_match_a,
            "p_set_a": self.p_set_a,
            "p_set_a_wins": list(self.p_set_a_wins),
            "scoreline_probabilities": dict(self.scoreline_probabilities),
            "most_likely_scoreline": self.most_likely_scoreline(),
            "expected_sets": self.expected_sets,
            "expected_total_games": self.expected_total_games,
        }


@runtime_checkable
class SetScoreModel(Protocol):
    """Fit on a train fold, then queried per match.

    ``predict_set_score`` returns ``None`` to skip a match (unsupported
    format, too little player history). Callers pair that with
    ``skip_reason`` so skips are explainable instead of silent.
    """

    model_version: str

    def fit(self, train: Sequence[TennisMatchRecord]) -> None: ...

    def predict_set_score(
        self, match: TennisMatchRecord
    ) -> SetScorePrediction | None: ...

    def skip_reason(self, match: TennisMatchRecord) -> str | None: ...


def per_set_probability_from_match(p_match_a: float) -> float:
    """Invert ``P = s²(3 - 2s)`` for best-of-3 (monotone → bisection)."""
    target = min(max(float(p_match_a), 0.0), 1.0)
    low, high = 0.0, 1.0
    for _ in range(60):
        mid = (low + high) / 2.0
        if best_of_three_match_probability(mid) < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def best_of_three_match_probability(p_set: float) -> float:
    """P(win best-of-3) given a constant per-set probability."""
    return p_set * p_set * (3.0 - 2.0 * p_set)


class EloSetScoreModel:
    """Career Elo → per-set probability → best-of-3 scoreline distribution.

    Sequential like the Elo models: ``fit`` warms on the train fold and
    ``observe`` absorbs a result only after the harness has predicted every
    match in the same start-time batch.
    """

    def __init__(
        self,
        *,
        min_prior_matches: int = 5,
        min_prior_sets: int = 10,
        elo: CareerEloModel | None = None,
    ) -> None:
        self.model_version = SET_SCORE_MODEL_VERSION
        self._min_prior_matches = min_prior_matches
        self._min_prior_sets = min_prior_sets
        self._elo = elo or CareerEloModel()
        self._reset_counters()

    def fit(self, train: Sequence[TennisMatchRecord]) -> None:
        self._reset_counters()
        ordered = sorted(
            (match for match in train if match.is_finished),
            key=lambda match: (match.scheduled_start_at, match.id),
        )
        self._elo.fit(ordered)
        for match in ordered:
            self._absorb(match)

    def observe(self, match: TennisMatchRecord) -> None:
        self._elo.observe(match)
        self._absorb(match)

    def skip_reason(self, match: TennisMatchRecord) -> str | None:
        if match.best_of is not None and int(match.best_of) != 3:
            return f"{SKIP_UNSUPPORTED_BEST_OF}:best_of={int(match.best_of)}"
        a_matches = self._matches_by_player.get(match.player_a_id, 0)
        b_matches = self._matches_by_player.get(match.player_b_id, 0)
        a_sets = self._sets_by_player.get(match.player_a_id, 0)
        b_sets = self._sets_by_player.get(match.player_b_id, 0)
        if (
            a_matches < self._min_prior_matches
            or b_matches < self._min_prior_matches
            or a_sets < self._min_prior_sets
            or b_sets < self._min_prior_sets
        ):
            return (
                f"{SKIP_INSUFFICIENT_HISTORY}:"
                f"a_matches={a_matches},a_sets={a_sets},"
                f"b_matches={b_matches},b_sets={b_sets}"
            )
        return None

    def predict_set_score(
        self, match: TennisMatchRecord
    ) -> SetScorePrediction | None:
        if self.skip_reason(match) is not None:
            return None
        prob_a = self._elo.predict_proba(match)
        if prob_a is None:
            return None
        p_match_a = validate_probability(prob_a)
        p_set = per_set_probability_from_match(p_match_a)

        straight_given_a = self._blend_straight_rate(1.0 / (3.0 - 2.0 * p_set))
        straight_given_b = self._blend_straight_rate(1.0 / (1.0 + 2.0 * p_set))
        probabilities = {
            "2-0": p_match_a * straight_given_a,
            "2-1": p_match_a * (1.0 - straight_given_a),
            "1-2": (1.0 - p_match_a) * (1.0 - straight_given_b),
            "0-2": (1.0 - p_match_a) * straight_given_b,
        }
        total = sum(probabilities.values())
        probabilities = {key: value / total for key, value in probabilities.items()}

        straight_mass = probabilities["2-0"] + probabilities["0-2"]
        expected_sets = 2.0 * straight_mass + 3.0 * (1.0 - straight_mass)
        return SetScorePrediction(
            match_id=match.id,
            model_version=self.model_version,
            best_of=3,
            p_match_a=p_match_a,
            p_set_a_wins=(p_set, p_set, p_set),
            scoreline_probabilities=probabilities,
            expected_sets=expected_sets,
            expected_total_games=expected_sets * self._mean_games_per_set(),
        )

    def _blend_straight_rate(self, independent: float) -> float:
        """Recalibrate the independence split onto the observed base rate.

        A single log-odds intercept, shrunk toward zero while history is
        thin. Averaging toward the observed rate directly would flatten the
        split into a constant once history is large, throwing away the one
        thing the independence term contributes: bigger favourites close
        matches out in straight sets more often.
        """
        observed = self._empirical_straight_rate()
        if observed is None:
            adjusted = independent
        else:
            n = float(self._scoreline_matches)
            weight = n / (n + STRAIGHT_RATE_PRIOR_STRENGTH)
            # logit(0.5) == 0, so the intercept is exactly the observed rate's
            # log-odds: an even match predicts the base rate, favourites more.
            intercept = weight * _logit(observed)
            adjusted = _sigmoid(_logit(independent) + intercept)
        return min(
            max(adjusted, _MIN_CONDITIONAL_STRAIGHT), _MAX_CONDITIONAL_STRAIGHT
        )

    def _empirical_straight_rate(self) -> float | None:
        if self._scoreline_matches == 0:
            return None
        return self._straight_matches / self._scoreline_matches

    def _mean_games_per_set(self) -> float:
        if self._counted_sets == 0:
            return DEFAULT_GAMES_PER_SET
        return self._counted_games / self._counted_sets

    def _absorb(self, match: TennisMatchRecord) -> None:
        if not match.counts_for_strength:
            return
        completed = parse_completed_sets(match.set_scores)
        if not completed:
            return
        self._matches_by_player[match.player_a_id] = (
            self._matches_by_player.get(match.player_a_id, 0) + 1
        )
        self._matches_by_player[match.player_b_id] = (
            self._matches_by_player.get(match.player_b_id, 0) + 1
        )
        for player_id in (match.player_a_id, match.player_b_id):
            self._sets_by_player[player_id] = (
                self._sets_by_player.get(player_id, 0) + len(completed)
            )
        self._counted_sets += len(completed)
        self._counted_games += sum(games_a + games_b for _, games_a, games_b, _ in completed)
        # Straight-sets frequency is only meaningful for best-of-3 shapes.
        if (match.best_of or 3) != 3 or len(completed) not in (2, 3):
            return
        self._scoreline_matches += 1
        if len(completed) == 2:
            self._straight_matches += 1

    def _reset_counters(self) -> None:
        self._matches_by_player: dict[str, int] = {}
        self._sets_by_player: dict[str, int] = {}
        self._scoreline_matches = 0
        self._straight_matches = 0
        self._counted_sets = 0
        self._counted_games = 0


def _logit(p: float) -> float:
    clamped = min(max(p, 1e-6), 1.0 - 1e-6)
    return math.log(clamped / (1.0 - clamped))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


__all__ = [
    "DEFAULT_GAMES_PER_SET",
    "SCORELINES",
    "SET_SCORE_MODEL_VERSION",
    "SKIP_INSUFFICIENT_HISTORY",
    "SKIP_UNSUPPORTED_BEST_OF",
    "EloSetScoreModel",
    "SetScoreModel",
    "SetScorePrediction",
    "best_of_three_match_probability",
    "per_set_probability_from_match",
]
