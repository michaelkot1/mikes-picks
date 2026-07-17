"""Calibration-first metrics for 1X2 predictions.

Brier and log loss are the headline numbers (calibration over accuracy per
AGENTS.md); the reliability table and expected calibration error make the
probability quality inspectable without plotting dependencies.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from models.base import OUTCOMES, Probabilities

_LOG_EPS = 1e-15
DEFAULT_RELIABILITY_BINS = 10


def multiclass_brier(probs: Probabilities, outcome_index: int) -> float:
    """Sum of squared errors across the three outcomes (0 best, 2 worst)."""
    return sum(
        (p - (1.0 if index == outcome_index else 0.0)) ** 2
        for index, p in enumerate(probs)
    )


def log_loss(probs: Probabilities, outcome_index: int) -> float:
    """Negative log likelihood of the realized outcome, clipped for safety."""
    return -math.log(max(probs[outcome_index], _LOG_EPS))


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
    predictions: Sequence[Probabilities],
    outcome_indices: Sequence[int],
) -> MetricSummary:
    if len(predictions) != len(outcome_indices):
        raise ValueError("predictions and outcomes must align")
    if not predictions:
        return MetricSummary(matches=0, brier=float("nan"), log_loss=float("nan"))
    count = len(predictions)
    return MetricSummary(
        matches=count,
        brier=sum(
            multiclass_brier(probs, outcome)
            for probs, outcome in zip(predictions, outcome_indices)
        )
        / count,
        log_loss=sum(
            log_loss(probs, outcome)
            for probs, outcome in zip(predictions, outcome_indices)
        )
        / count,
    )


def reliability_table(
    predictions: Sequence[Probabilities],
    outcome_indices: Sequence[int],
    *,
    bins: int = DEFAULT_RELIABILITY_BINS,
) -> dict[str, list[dict[str, float]]]:
    """Binned predicted-vs-observed frequencies per outcome (JSON-friendly)."""
    table: dict[str, list[dict[str, float]]] = {}
    for outcome, name in enumerate(OUTCOMES):
        rows: list[dict[str, float]] = []
        for bin_index in range(bins):
            lower = bin_index / bins
            upper = (bin_index + 1) / bins
            in_bin = [
                (probs[outcome], 1.0 if actual == outcome else 0.0)
                for probs, actual in zip(predictions, outcome_indices)
                if lower <= probs[outcome] < upper
                or (bin_index == bins - 1 and probs[outcome] == 1.0)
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
        table[name] = rows
    return table


def expected_calibration_error(
    predictions: Sequence[Probabilities],
    outcome_indices: Sequence[int],
    *,
    bins: int = DEFAULT_RELIABILITY_BINS,
) -> float:
    """Count-weighted |predicted - observed| gap averaged over the 3 classes."""
    if not predictions:
        return float("nan")
    table = reliability_table(predictions, outcome_indices, bins=bins)
    total = float(len(predictions))
    per_class = []
    for rows in table.values():
        per_class.append(
            sum(
                row["count"]
                * abs(row["mean_predicted"] - row["observed_frequency"])
                for row in rows
            )
            / total
        )
    return sum(per_class) / len(per_class)
