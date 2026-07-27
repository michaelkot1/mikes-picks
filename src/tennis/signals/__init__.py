"""Tennis edge vs Kalshi and paper signals (probabilities, not order commands).

T-M5: binary player_a/player_b edge, tennis-prefixed paper ledger, no live orders.
Ops edges CLI defaults to UTC today-only (see ``tennis.signals.cli``).
"""

from tennis.signals.edge import FEE_NOTE, compute_edge
from tennis.signals.predict import DEFAULT_PAPER_MODEL_VERSION

__all__ = [
    "FEE_NOTE",
    "DEFAULT_PAPER_MODEL_VERSION",
    "compute_edge",
]
