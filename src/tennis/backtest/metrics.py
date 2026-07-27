"""Calibration-first metrics for binary tennis match-winner predictions.

Brier and log loss are the headline numbers; the reliability table and
expected calibration error make probability quality inspectable without
plotting dependencies.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

_LOG_EPS = 1e-15
DEFAULT_RELIABILITY_BINS = 10


def binary_brier(prob_a: float, outcome_a: int) -> float:
    """Squared error for P(player A wins); outcome_a is 0 or 1."""
    return (prob_a - float(outcome_a)) ** 2


def log_loss(prob_a: float, outcome_a: int) -> float:
    """Negative log likelihood of the realized winner, clipped for safety."""
    p = max(min(prob_a, 1.0 - _LOG_EPS), _LOG_EPS)
    if outcome_a == 1:
        return -math.log(p)
    return -math.log(1.0 - p)


@dataclass(frozen=True)
class MetricSummary:
    matches: int
    brier: float
    log_loss: float

    def to_payload(self) -> dict[str, object]:
        return {
            "matches": self.matches,
            "brier": self.brier,
            "log_loss": self.log_loss,
        }


def summarize(
    predictions: Sequence[float],
    outcomes: Sequence[int],
) -> MetricSummary:
    if len(predictions) != len(outcomes):
        raise ValueError("predictions and outcomes must align")
    if not predictions:
        return MetricSummary(matches=0, brier=float("nan"), log_loss=float("nan"))
    count = len(predictions)
    return MetricSummary(
        matches=count,
        brier=sum(
            binary_brier(p, y) for p, y in zip(predictions, outcomes)
        )
        / count,
        log_loss=sum(log_loss(p, y) for p, y in zip(predictions, outcomes))
        / count,
    )


def reliability_table(
    predictions: Sequence[float],
    outcomes: Sequence[int],
    *,
    bins: int = DEFAULT_RELIABILITY_BINS,
) -> list[dict[str, float]]:
    """Binned predicted-vs-observed frequencies for P(player A wins)."""
    rows: list[dict[str, float]] = []
    for bin_index in range(bins):
        lower = bin_index / bins
        upper = (bin_index + 1) / bins
        in_bin = [
            (p, float(y))
            for p, y in zip(predictions, outcomes)
            if lower <= p < upper or (bin_index == bins - 1 and p == 1.0)
        ]
        if not in_bin:
            continue
        rows.append(
            {
                "bin_lower": lower,
                "bin_upper": upper,
                "count": float(len(in_bin)),
                "mean_predicted": sum(p for p, _ in in_bin) / len(in_bin),
                "observed_frequency": sum(y for _, y in in_bin) / len(in_bin),
            }
        )
    return rows


def expected_calibration_error(
    predictions: Sequence[float],
    outcomes: Sequence[int],
    *,
    bins: int = DEFAULT_RELIABILITY_BINS,
) -> float:
    """Count-weighted |predicted - observed| over reliability bins."""
    if not predictions:
        return float("nan")
    table = reliability_table(predictions, outcomes, bins=bins)
    total = float(len(predictions))
    return sum(
        row["count"] * abs(row["mean_predicted"] - row["observed_frequency"])
        for row in table
    ) / total
