"""Entry and exit trading signals; paper ledger (no live orders)."""

from signals.edge import (
    EdgeComputationError,
    compute_edge,
    edges_for_snapshots,
    model_vs_market_metrics,
    require_1x2_mapping,
)
from signals.entry import EntryPolicy
from signals.exit import ExitPolicy
from signals.models import EdgeObservation, EntrySignal, ExitSignal, Prediction
from signals.paper import PaperConfig, PaperSimulator
from signals.report import PaperReport, build_paper_report
from signals.repository import SignalRepository

__all__ = [
    "EdgeComputationError",
    "EdgeObservation",
    "EntryPolicy",
    "EntrySignal",
    "ExitPolicy",
    "ExitSignal",
    "PaperConfig",
    "PaperReport",
    "PaperSimulator",
    "Prediction",
    "SignalRepository",
    "build_paper_report",
    "compute_edge",
    "edges_for_snapshots",
    "model_vs_market_metrics",
    "require_1x2_mapping",
]
