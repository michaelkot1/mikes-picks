"""Parameterized entry policy (M5-2). Thresholds come from settings/config."""

from __future__ import annotations

from dataclasses import dataclass

from signals.models import EdgeObservation, EntrySignal


@dataclass(frozen=True)
class EntryPolicy:
    """Enter when conservative edge clears the configured minimum.

    ``min_edge`` and ``uncertainty_margin`` are never module constants —
    construct from ``Settings`` or an explicit config object.
    """

    min_edge: float
    uncertainty_margin: float

    def __post_init__(self) -> None:
        if self.min_edge < 0.0:
            raise ValueError("min_edge must be >= 0")
        if not 0.0 <= self.uncertainty_margin <= 1.0:
            raise ValueError("uncertainty_margin must be within [0, 1]")

    @classmethod
    def from_settings(cls, settings: object) -> EntryPolicy:
        return cls(
            min_edge=float(getattr(settings, "signal_min_entry_edge")),
            uncertainty_margin=float(getattr(settings, "signal_uncertainty_margin")),
        )

    def to_payload(self) -> dict[str, float]:
        return {
            "min_edge": self.min_edge,
            "uncertainty_margin": self.uncertainty_margin,
        }

    def evaluate(self, edge: EdgeObservation) -> EntrySignal:
        # Prefer the observation's own lower-bound edge; if the caller used a
        # different uncertainty than the policy margin, recompute conservatively.
        lower = max(0.0, edge.model_probability - self.uncertainty_margin)
        break_even = float(edge.break_even_probability)
        conservative = lower - break_even
        if conservative >= self.min_edge:
            return EntrySignal(
                edge=edge,
                should_enter=True,
                reason=(
                    f"conservative_edge={conservative:.4f} "
                    f">= min_edge={self.min_edge:.4f}"
                ),
            )
        return EntrySignal(
            edge=edge,
            should_enter=False,
            reason=(
                f"conservative_edge={conservative:.4f} "
                f"< min_edge={self.min_edge:.4f}"
            ),
        )
