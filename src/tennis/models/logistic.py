"""Logistic baseline on leakage-safe pre-match features + Elo gaps (T3-6).

Fits sklearn ``LogisticRegression`` on the train fold. Walk-forward isotonic
calibration is applied separately via ``tennis.backtest.harness.calibrate_run``
(earlier folds only) — this module never fits a calibrator on the eval fold.
"""

from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression

from tennis.features.builder import (
    FeatureConfig,
    FeatureRow,
    RankingRecord,
    TennisMatchRecord,
    build_features,
)
from tennis.features.ratings import EloConfig, elo_win_probability
from tennis.models.base import match_player_a_won, validate_probability
from tennis.models.elo import CareerEloModel


class LogisticFeatureModel:
    """Logistic on ranking / form / H2H / rest / set rates + career Elo gap.

    T3-6 ladder name in docs; pair with ``calibrate_run`` for isotonic
    reliability gains without fitting calibration on the held-out fold.
    """

    def __init__(
        self,
        rankings: Iterable[RankingRecord] = (),
        *,
        feature_config: FeatureConfig = FeatureConfig(),
        elo_config: EloConfig | None = None,
    ) -> None:
        self.model_version = "tennis-logistic-v1"
        self._rankings = list(rankings)
        self._feature_config = feature_config
        self._elo_config = elo_config or EloConfig.career()
        self._clf: LogisticRegression | None = None
        self._elo = CareerEloModel(config=self._elo_config)
        self._history: list[TennisMatchRecord] = []

    def fit(self, train: Sequence[TennisMatchRecord]) -> None:
        finished = [
            match
            for match in train
            if match.is_finished and match.winner_player_id is not None
        ]
        self._history = list(finished)
        self._elo.fit(finished)

        rows_by_id = {
            row.match_id: row
            for row in build_features(
                finished, self._rankings, config=self._feature_config
            )
        }
        # Sequential Elo gaps at prediction time (no update with current match).
        elo_probe = CareerEloModel(config=self._elo_config)
        X: list[list[float]] = []
        y: list[int] = []
        for match in sorted(
            finished, key=lambda m: (m.scheduled_start_at, m.id)
        ):
            row = rows_by_id[match.id]
            ra = elo_probe._ratings.get(
                match.player_a_id, self._elo_config.initial_rating
            )
            rb = elo_probe._ratings.get(
                match.player_b_id, self._elo_config.initial_rating
            )
            X.append(_feature_vector(row, ra, rb))
            y.append(match_player_a_won(match))
            elo_probe.observe(match)

        if len(X) < 4 or len(set(y)) < 2:
            self._clf = None
            return
        self._clf = LogisticRegression(max_iter=500, solver="lbfgs")
        self._clf.fit(np.asarray(X, dtype=float), np.asarray(y, dtype=int))

    def predict_proba(self, match: TennisMatchRecord) -> float | None:
        rows = build_features(
            [*self._history, match],
            self._rankings,
            config=self._feature_config,
        )
        row = next(r for r in rows if r.match_id == match.id)
        ra = self._elo._ratings.get(
            match.player_a_id, self._elo_config.initial_rating
        )
        rb = self._elo._ratings.get(
            match.player_b_id, self._elo_config.initial_rating
        )
        if self._clf is None:
            return self._elo.predict_proba(match)
        vector = np.asarray([_feature_vector(row, ra, rb)], dtype=float)
        return validate_probability(
            float(self._clf.predict_proba(vector)[0][1])
        )

    def observe(self, match: TennisMatchRecord) -> None:
        self._elo.observe(match)
        if match.is_finished and match.winner_player_id is not None:
            self._history.append(match)


# Alias matching the T3-6 task wording.
CalibratedLogisticModel = LogisticFeatureModel


def _feature_vector(
    row: FeatureRow, rating_a: float, rating_b: float
) -> list[float]:
    ranking_gap = 0.0 if row.ranking_gap is None else float(row.ranking_gap)
    rest_a = 0.0 if row.player_a_rest_days is None else float(row.player_a_rest_days)
    rest_b = 0.0 if row.player_b_rest_days is None else float(row.player_b_rest_days)
    return [
        ranking_gap,
        rating_a - rating_b,
        elo_win_probability(rating_a, rating_b),
        row.player_a_recent_win_rate - row.player_b_recent_win_rate,
        row.player_a_h2h_win_rate - row.player_b_h2h_win_rate,
        row.player_a_set_win_rate - row.player_b_set_win_rate,
        rest_a - rest_b,
        _surface_code(row.surface),
    ]


def _surface_code(surface: str | None) -> float:
    if surface is None:
        return 0.0
    key = surface.strip().lower()
    return {"hard": 1.0, "clay": 2.0, "grass": 3.0, "carpet": 4.0}.get(key, 0.0)
