"""Honest post-kickoff / live edge policy for the display board (T9-6).

Stage 1 BUY/PASS math stays in ``compute_board_edge`` + ``EntryPolicy``.
This module only classifies match phase and rewrites the *trade signal*
so a live mid vs pre-match model is never shown as a fresh BUY.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

__all__ = [
    "MatchPhase",
    "FINISHED_STATUSES",
    "LIVE_STATUSES",
    "PRE_KICKOFF_STATUSES",
    "classify_match_phase",
    "apply_live_edge_policy",
    "phase_badge",
]


class MatchPhase(str, Enum):
    PRE_KICKOFF = "pre_kickoff"
    IN_PLAY = "in_play"
    FINISHED = "finished"


FINISHED_STATUSES = frozenset(
    {
        "finished",
        "completed",
        "retired",
        "walkover",
        "cancelled",
        "canceled",
        "abandoned",
        "wo",
    }
)

LIVE_STATUSES = frozenset({"live", "in_progress", "inprogress", "playing"})

PRE_KICKOFF_STATUSES = frozenset({"scheduled", "upcoming", "not_started"})


def classify_match_phase(
    *,
    now: datetime,
    kickoff_at: datetime,
    status: str | None,
) -> MatchPhase:
    """Classify a match for live-edge display policy.

    Finished statuses win even if kickoff is still in the future (data quirks).
    Live statuses or ``now >= kickoff`` → in_play; else pre_kickoff.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if kickoff_at.tzinfo is None:
        kickoff_at = kickoff_at.replace(tzinfo=timezone.utc)

    normalized = (status or "").strip().lower()
    if normalized in FINISHED_STATUSES:
        return MatchPhase.FINISHED
    if normalized in LIVE_STATUSES:
        return MatchPhase.IN_PLAY
    if now >= kickoff_at:
        return MatchPhase.IN_PLAY
    return MatchPhase.PRE_KICKOFF


def phase_badge(phase: MatchPhase | str) -> str:
    """Short UI badge for the phase."""
    value = phase.value if isinstance(phase, MatchPhase) else str(phase)
    return {
        MatchPhase.PRE_KICKOFF.value: "PRE",
        MatchPhase.IN_PLAY.value: "LIVE",
        MatchPhase.FINISHED.value: "DONE",
    }.get(value, value.upper()[:4])


def apply_live_edge_policy(
    *,
    phase: MatchPhase,
    decision: str,
    reason: str,
    live_break_even: float | None = None,
) -> dict[str, Any]:
    """Rewrite decision/reason for honesty; never invents a new BUY.

    Returns keys: ``decision``, ``reason``, ``policy_phase``,
    ``live_break_even`` (passthrough), ``signal_actionable`` (bool).
    """
    if phase is MatchPhase.PRE_KICKOFF:
        return {
            "decision": decision,
            "reason": reason,
            "policy_phase": phase.value,
            "live_break_even": live_break_even,
            "signal_actionable": decision == "BUY",
        }
    if phase is MatchPhase.FINISHED:
        base = reason if reason else "match_finished"
        return {
            "decision": "PASS",
            "reason": f"finished:{base}",
            "policy_phase": phase.value,
            "live_break_even": live_break_even,
            "signal_actionable": False,
        }
    # in_play — never BUY from live mid vs pre-match model
    frozen = reason if reason else "pre_match_signal"
    return {
        "decision": "WATCH",
        "reason": f"live_watch:{frozen}",
        "policy_phase": phase.value,
        "live_break_even": live_break_even,
        "signal_actionable": False,
    }
