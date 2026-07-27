"""Independent-Poisson goal model: attack/defense strengths → 1X2.

The first generative rung: each side's goals are independent Poisson draws.

* League base rates ``mu_home`` / ``mu_away`` are the train-fold average home
  and away goals per match.
* Multiplicative team strengths (attack, defense) are fit by iterative
  proportional scaling on the train fold, then shrunk toward 1.0 by a
  pseudo-match prior so thin samples do not produce extreme strengths.
* ``lambda_home = mu_home * attack[home] * defense[away]`` (and mirrored for
  the away side); a truncated scoreline matrix converts the two rates into
  home/draw/away probabilities.

The Dixon–Coles low-score correlation correction is deliberately omitted for
now: with a single ~540-match season there is little data to estimate the
extra ``rho`` parameter, and the independent model keeps the rung simple and
interpretable. Revisit once multi-season history exists.

Teams unseen in the train fold get neutral strengths (1.0). Strengths are fit
per fold only (no ``observe``); refitting on each expanding train window is
how this model walks forward.
"""

from __future__ import annotations

import math
from typing import Sequence

from features.builder import MatchRecord
from models.base import Probabilities, validate_probabilities

DEFAULT_MAX_GOALS = 10
DEFAULT_ITERATIONS = 25
DEFAULT_PRIOR_MATCHES = 5.0
_MIN_RATE = 1e-6


class PoissonModel:
    def __init__(
        self,
        *,
        max_goals: int = DEFAULT_MAX_GOALS,
        iterations: int = DEFAULT_ITERATIONS,
        prior_matches: float = DEFAULT_PRIOR_MATCHES,
    ) -> None:
        self.model_version = "poisson-independent-v1"
        self._max_goals = max_goals
        self._iterations = iterations
        self._prior_matches = prior_matches
        self._mu_home: float | None = None
        self._mu_away: float | None = None
        self._attack: dict[str, float] = {}
        self._defense: dict[str, float] = {}

    def fit(self, train: Sequence[MatchRecord]) -> None:
        finished = [match for match in train if match.is_finished]
        if not finished:
            self._mu_home = self._mu_away = 1.0
            self._attack, self._defense = {}, {}
            return
        self._mu_home = max(
            sum(match.home_score or 0 for match in finished) / len(finished),
            _MIN_RATE,
        )
        self._mu_away = max(
            sum(match.away_score or 0 for match in finished) / len(finished),
            _MIN_RATE,
        )
        self._attack, self._defense = self._fit_strengths(finished)

    def predict_1x2(self, match: MatchRecord) -> Probabilities | None:
        if self._mu_home is None or self._mu_away is None:
            raise RuntimeError("fit() must be called before predict_1x2()")
        lambda_home = max(
            self._mu_home
            * self._attack.get(match.home_team_id, 1.0)
            * self._defense.get(match.away_team_id, 1.0),
            _MIN_RATE,
        )
        lambda_away = max(
            self._mu_away
            * self._attack.get(match.away_team_id, 1.0)
            * self._defense.get(match.home_team_id, 1.0),
            _MIN_RATE,
        )
        return self.rates_to_1x2(lambda_home, lambda_away)

    def expected_goals(self, match: MatchRecord) -> tuple[float, float]:
        """Expose (lambda_home, lambda_away) for tests and diagnostics."""
        if self._mu_home is None or self._mu_away is None:
            raise RuntimeError("fit() must be called before expected_goals()")
        return (
            self._mu_home
            * self._attack.get(match.home_team_id, 1.0)
            * self._defense.get(match.away_team_id, 1.0),
            self._mu_away
            * self._attack.get(match.away_team_id, 1.0)
            * self._defense.get(match.home_team_id, 1.0),
        )

    def rates_to_1x2(self, lambda_home: float, lambda_away: float) -> Probabilities:
        matrix = self.rates_to_joint_matrix(lambda_home, lambda_away)
        p_home = p_draw = p_away = 0.0
        for home_goals, row in enumerate(matrix):
            for away_goals, joint in enumerate(row):
                if home_goals > away_goals:
                    p_home += joint
                elif home_goals == away_goals:
                    p_draw += joint
                else:
                    p_away += joint
        total = p_home + p_draw + p_away  # truncation leaves total slightly < 1
        return validate_probabilities(
            (p_home / total, p_draw / total, p_away / total)
        )

    def rates_to_joint_matrix(
        self, lambda_home: float, lambda_away: float
    ) -> list[list[float]]:
        """Independent Poisson joint P(home=i, away=j), truncated and renormalized."""
        home_pmf = _poisson_pmf(lambda_home, self._max_goals)
        away_pmf = _poisson_pmf(lambda_away, self._max_goals)
        matrix = [
            [p_h * p_a for p_a in away_pmf]
            for p_h in home_pmf
        ]
        total = sum(sum(row) for row in matrix)
        if total <= 0:
            n = self._max_goals + 1
            return [[1.0 / (n * n) for _ in range(n)] for _ in range(n)]
        return [[cell / total for cell in row] for row in matrix]

    def predict_btts(self, match: MatchRecord) -> float:
        """P(both teams score ≥ 1) from the independent Poisson joint matrix."""
        lambda_home, lambda_away = self.expected_goals(match)
        return self.rates_to_btts(lambda_home, lambda_away)

    def rates_to_btts(self, lambda_home: float, lambda_away: float) -> float:
        matrix = self.rates_to_joint_matrix(lambda_home, lambda_away)
        p_btts = 0.0
        for home_goals, row in enumerate(matrix):
            for away_goals, joint in enumerate(row):
                if home_goals >= 1 and away_goals >= 1:
                    p_btts += joint
        return p_btts

    def predict_total(self, match: MatchRecord, line: float) -> float:
        """P(total goals > line) for an over/under line (e.g. 2.5)."""
        lambda_home, lambda_away = self.expected_goals(match)
        return self.rates_to_total_over(lambda_home, lambda_away, line)

    def rates_to_total_over(
        self, lambda_home: float, lambda_away: float, line: float
    ) -> float:
        if line < 0:
            raise ValueError("total line must be >= 0")
        matrix = self.rates_to_joint_matrix(lambda_home, lambda_away)
        p_over = 0.0
        for home_goals, row in enumerate(matrix):
            for away_goals, joint in enumerate(row):
                if home_goals + away_goals > line:
                    p_over += joint
        return p_over

    def _fit_strengths(
        self, finished: list[MatchRecord]
    ) -> tuple[dict[str, float], dict[str, float]]:
        assert self._mu_home is not None and self._mu_away is not None
        teams = sorted(
            {match.home_team_id for match in finished}
            | {match.away_team_id for match in finished}
        )
        attack = {team: 1.0 for team in teams}
        defense = {team: 1.0 for team in teams}
        scored: dict[str, float] = {team: 0.0 for team in teams}
        conceded: dict[str, float] = {team: 0.0 for team in teams}
        played: dict[str, float] = {team: 0.0 for team in teams}
        for match in finished:
            assert match.home_score is not None and match.away_score is not None
            scored[match.home_team_id] += match.home_score
            scored[match.away_team_id] += match.away_score
            conceded[match.home_team_id] += match.away_score
            conceded[match.away_team_id] += match.home_score
            played[match.home_team_id] += 1.0
            played[match.away_team_id] += 1.0

        prior = self._prior_matches
        mu_mean = (self._mu_home + self._mu_away) / 2.0
        for _ in range(self._iterations):
            expected_for = {team: 0.0 for team in teams}
            expected_against = {team: 0.0 for team in teams}
            for match in finished:
                home, away = match.home_team_id, match.away_team_id
                expected_for[home] += self._mu_home * defense[away]
                expected_against[away] += self._mu_home * attack[home]
                expected_for[away] += self._mu_away * defense[home]
                expected_against[home] += self._mu_away * attack[away]
            # attack[t] = observed / expected-at-unit-attack, with
            # pseudo-matches at the league-average rate shrinking toward 1.0.
            attack = {
                team: (scored[team] + prior * mu_mean)
                / (expected_for[team] + prior * mu_mean)
                for team in teams
            }
            defense = {
                team: (conceded[team] + prior * mu_mean)
                / (expected_against[team] + prior * mu_mean)
                for team in teams
            }
            attack = _normalize_to_unit_mean(attack)
            defense = _normalize_to_unit_mean(defense)
        return attack, defense


def _poisson_pmf(rate: float, max_goals: int) -> list[float]:
    return [
        math.exp(-rate) * rate**goals / math.factorial(goals)
        for goals in range(max_goals + 1)
    ]


def _normalize_to_unit_mean(values: dict[str, float]) -> dict[str, float]:
    mean = sum(values.values()) / len(values)
    return {team: value / mean for team, value in values.items()}
