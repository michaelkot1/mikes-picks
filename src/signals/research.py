"""Offline research sweeps for M7-R1 entry timing and M7-R4 exit policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from features.builder import MatchRecord
from markets.models import MarketMatchMapping, MarketSnapshot
from signals.entry import EntryPolicy
from signals.exit import ExitPolicy
from signals.models import Prediction
from signals.paper import PaperConfig, PaperSimulator
from signals.report import PaperReport, build_paper_report
from signals.timing import EntryTimingPolicy


@dataclass(frozen=True)
class SweepRow:
    label: str
    timing: dict[str, object]
    exit: dict[str, object]
    report: PaperReport

    def to_payload(self) -> dict[str, object]:
        return {
            "label": self.label,
            "timing": self.timing,
            "exit": self.exit,
            "net_pnl": self.report.net_pnl,
            "roi": self.report.roi,
            "trades": self.report.trades,
            "entry_signals_fired": self.report.entry_signals_fired,
            "hit_rate": self.report.hit_rate,
            "hold_to_settlement_net_pnl": self.report.hold_to_settlement_net_pnl,
            "exit_vs_hold_pnl_delta": self.report.exit_vs_hold_pnl_delta,
            "max_drawdown": self.report.max_drawdown,
        }


DEFAULT_ENTRY_WINDOWS: tuple[tuple[str, EntryTimingPolicy], ...] = (
    ("first_signal_unbounded", EntryTimingPolicy(mode="first_signal")),
    (
        "first_signal_0_24h",
        EntryTimingPolicy(
            mode="first_signal", min_hours_to_kickoff=0.0, max_hours_to_kickoff=24.0
        ),
    ),
    (
        "first_signal_0_6h",
        EntryTimingPolicy(
            mode="first_signal", min_hours_to_kickoff=0.0, max_hours_to_kickoff=6.0
        ),
    ),
    (
        "first_signal_6_24h",
        EntryTimingPolicy(
            mode="first_signal", min_hours_to_kickoff=6.0, max_hours_to_kickoff=24.0
        ),
    ),
    (
        "window_1_12h",
        EntryTimingPolicy(
            mode="window", min_hours_to_kickoff=1.0, max_hours_to_kickoff=12.0
        ),
    ),
    ("always_late", EntryTimingPolicy(mode="always_late")),
)


def run_paper_with_policies(
    *,
    predictions: Sequence[Prediction],
    mappings: Sequence[MarketMatchMapping],
    snapshots_by_ticker: dict[str, list[MarketSnapshot]],
    matches_by_id: dict[str, MatchRecord],
    entry: EntryPolicy,
    exit_policy: ExitPolicy,
    timing: EntryTimingPolicy,
    contracts_per_trade: int = 1,
    min_ask_depth: int = 1,
) -> PaperReport:
    config = PaperConfig(
        contracts_per_trade=contracts_per_trade,
        min_ask_depth=min_ask_depth,
        entry=entry,
        exit=exit_policy,
        timing=timing,
    )
    result = PaperSimulator(config).run(
        predictions=predictions,
        mappings=mappings,
        snapshots_by_ticker=snapshots_by_ticker,
        matches_by_id=matches_by_id,
    )
    return build_paper_report(result)


def sweep_entry_timing(
    *,
    predictions: Sequence[Prediction],
    mappings: Sequence[MarketMatchMapping],
    snapshots_by_ticker: dict[str, list[MarketSnapshot]],
    matches_by_id: dict[str, MatchRecord],
    entry: EntryPolicy,
    exit_policy: ExitPolicy,
    windows: Sequence[tuple[str, EntryTimingPolicy]] | None = None,
    contracts_per_trade: int = 1,
    min_ask_depth: int = 1,
) -> list[SweepRow]:
    rows: list[SweepRow] = []
    for label, timing in windows or DEFAULT_ENTRY_WINDOWS:
        report = run_paper_with_policies(
            predictions=predictions,
            mappings=mappings,
            snapshots_by_ticker=snapshots_by_ticker,
            matches_by_id=matches_by_id,
            entry=entry,
            exit_policy=exit_policy,
            timing=timing,
            contracts_per_trade=contracts_per_trade,
            min_ask_depth=min_ask_depth,
        )
        rows.append(
            SweepRow(
                label=label,
                timing=timing.to_payload(),
                exit=exit_policy.to_payload(),
                report=report,
            )
        )
    return rows


def sweep_exit_policy(
    *,
    predictions: Sequence[Prediction],
    mappings: Sequence[MarketMatchMapping],
    snapshots_by_ticker: dict[str, list[MarketSnapshot]],
    matches_by_id: dict[str, MatchRecord],
    entry: EntryPolicy,
    timing: EntryTimingPolicy,
    uncertainty_margin: float,
    contracts_per_trade: int = 1,
    min_ask_depth: int = 1,
) -> list[SweepRow]:
    """Compare protect-profit / edge-evaporated configs vs force-hold."""
    variants: list[tuple[str, ExitPolicy]] = [
        (
            "force_hold",
            ExitPolicy(
                exit_edge_floor=0.0,
                profit_lock_dollars=0.05,
                uncertainty_margin=uncertainty_margin,
                force_hold=True,
            ),
        ),
        (
            "defaults_floor0_lock0.05",
            ExitPolicy(
                exit_edge_floor=0.0,
                profit_lock_dollars=0.05,
                uncertainty_margin=uncertainty_margin,
                force_hold=False,
            ),
        ),
        (
            "floor0_lock0.10",
            ExitPolicy(
                exit_edge_floor=0.0,
                profit_lock_dollars=0.10,
                uncertainty_margin=uncertainty_margin,
                force_hold=False,
            ),
        ),
        (
            "floor_neg0.02_lock0.05",
            ExitPolicy(
                exit_edge_floor=-0.02,
                profit_lock_dollars=0.05,
                uncertainty_margin=uncertainty_margin,
                force_hold=False,
            ),
        ),
        (
            "profit_lock_only",
            ExitPolicy(
                exit_edge_floor=-1.0,
                profit_lock_dollars=0.05,
                uncertainty_margin=uncertainty_margin,
                force_hold=False,
            ),
        ),
        (
            "edge_evap_only",
            ExitPolicy(
                exit_edge_floor=0.0,
                profit_lock_dollars=10.0,
                uncertainty_margin=uncertainty_margin,
                force_hold=False,
            ),
        ),
    ]
    rows: list[SweepRow] = []
    for label, exit_policy in variants:
        report = run_paper_with_policies(
            predictions=predictions,
            mappings=mappings,
            snapshots_by_ticker=snapshots_by_ticker,
            matches_by_id=matches_by_id,
            entry=entry,
            exit_policy=exit_policy,
            timing=timing,
            contracts_per_trade=contracts_per_trade,
            min_ask_depth=min_ask_depth,
        )
        rows.append(
            SweepRow(
                label=label,
                timing=timing.to_payload(),
                exit=exit_policy.to_payload(),
                report=report,
            )
        )
    return rows


def recommend_entry_window(rows: Sequence[SweepRow]) -> dict[str, object]:
    """Pick a provisional default from sweep rows (research heuristic only)."""
    if not rows:
        return {
            "recommended_mode": "first_signal",
            "recommended_max_hours_to_kickoff": 24.0,
            "reason": "empty sweep — keep M7-R1 provisional 0–24h first_signal",
        }
    # Prefer positive trade count; among those, best net_pnl; tie-break fewer
    # hours (tighter window) then label.
    scored = sorted(
        rows,
        key=lambda r: (
            r.report.trades > 0,
            r.report.net_pnl,
            -(
                float(r.timing.get("max_hours_to_kickoff") or 1e9)
                if r.timing.get("max_hours_to_kickoff") is not None
                else 1e9
            ),
            r.label,
        ),
        reverse=True,
    )
    best = scored[0]
    return {
        "recommended_label": best.label,
        "recommended_mode": best.timing.get("mode"),
        "recommended_min_hours_to_kickoff": best.timing.get("min_hours_to_kickoff"),
        "recommended_max_hours_to_kickoff": best.timing.get("max_hours_to_kickoff"),
        "net_pnl": best.report.net_pnl,
        "trades": best.report.trades,
        "reason": (
            "Best archive net_pnl among configs with trades; "
            "owner must confirm before SPEC sign-off"
        ),
    }
