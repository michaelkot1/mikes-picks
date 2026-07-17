"""Conservative uncertainty estimates from strictly earlier folds only."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from models.base import Probabilities
from signals.models import Prediction


@dataclass(frozen=True)
class UncertaintyPolicy:
    """Fixed margin subtracted from model probability (settings-driven).

    When earlier-fold absolute errors are available, the margin is the max of
    the configured floor and the empirical mean absolute error for that
    outcome — never using the current fold's outcomes.
    """

    margin: float
    use_empirical_mae: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.margin <= 1.0:
            raise ValueError("uncertainty margin must be within [0, 1]")


def uncertainty_for_outcome(
    *,
    policy: UncertaintyPolicy,
    outcome_index: int,
    earlier_predictions: Sequence[Prediction] | Sequence[tuple[Probabilities, int]],
) -> float:
    """Return uncertainty using only strictly earlier predictions/outcomes."""
    if not policy.use_empirical_mae or not earlier_predictions:
        return policy.margin

    errors: list[float] = []
    for item in earlier_predictions:
        if isinstance(item, Prediction):
            # Without realized outcomes on Prediction alone we cannot compute
            # MAE; callers should pass (probs, outcome_index) tuples.
            continue
        probs, realized = item
        errors.append(abs(probs[outcome_index] - (1.0 if realized == outcome_index else 0.0)))
    if not errors:
        return policy.margin
    empirical = sum(errors) / len(errors)
    return max(policy.margin, empirical)


def attach_prediction_uncertainty(
    prediction: Prediction,
    *,
    policy: UncertaintyPolicy,
    earlier: Sequence[tuple[Probabilities, int]],
) -> Prediction:
    """Return a copy with per-outcome uncertainty from earlier folds only."""
    u_home = uncertainty_for_outcome(
        policy=policy, outcome_index=0, earlier_predictions=earlier
    )
    u_draw = uncertainty_for_outcome(
        policy=policy, outcome_index=1, earlier_predictions=earlier
    )
    u_away = uncertainty_for_outcome(
        policy=policy, outcome_index=2, earlier_predictions=earlier
    )
    return Prediction(
        match_id=prediction.match_id,
        model_version=prediction.model_version,
        predicted_at=prediction.predicted_at,
        kickoff_at=prediction.kickoff_at,
        p_home=prediction.p_home,
        p_draw=prediction.p_draw,
        p_away=prediction.p_away,
        uncertainty_home=u_home,
        uncertainty_draw=u_draw,
        uncertainty_away=u_away,
        fold_key=prediction.fold_key,
        fold_index=prediction.fold_index,
        feature_set_version=prediction.feature_set_version,
        source_run_key=prediction.source_run_key,
        id=prediction.id,
    )
