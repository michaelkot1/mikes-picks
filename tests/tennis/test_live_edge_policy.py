"""T9-6 live / post-kickoff edge policy unit tests."""

from __future__ import annotations

from datetime import datetime, timezone

from tennis.signals.live_edge_policy import (
    MatchPhase,
    apply_live_edge_policy,
    classify_match_phase,
    phase_badge,
)


def test_pre_kickoff_scheduled() -> None:
    phase = classify_match_phase(
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
        kickoff_at=datetime(2026, 7, 19, 19, 30, tzinfo=timezone.utc),
        status="scheduled",
    )
    assert phase is MatchPhase.PRE_KICKOFF
    patched = apply_live_edge_policy(
        phase=phase, decision="BUY", reason="conservative_edge ok"
    )
    assert patched["decision"] == "BUY"
    assert patched["signal_actionable"] is True
    assert phase_badge(phase) == "PRE"


def test_in_play_by_clock_never_buy() -> None:
    phase = classify_match_phase(
        now=datetime(2026, 7, 19, 20, 0, tzinfo=timezone.utc),
        kickoff_at=datetime(2026, 7, 19, 19, 30, tzinfo=timezone.utc),
        status="scheduled",
    )
    assert phase is MatchPhase.IN_PLAY
    patched = apply_live_edge_policy(
        phase=phase, decision="BUY", reason="would_have_bought", live_break_even=0.55
    )
    assert patched["decision"] == "WATCH"
    assert patched["reason"].startswith("live_watch:")
    assert patched["signal_actionable"] is False
    assert patched["live_break_even"] == 0.55
    assert phase_badge(phase) == "LIVE"


def test_in_play_by_live_status() -> None:
    phase = classify_match_phase(
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
        kickoff_at=datetime(2026, 7, 19, 19, 30, tzinfo=timezone.utc),
        status="live",
    )
    assert phase is MatchPhase.IN_PLAY


def test_finished_suppresses_buy() -> None:
    phase = classify_match_phase(
        now=datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc),
        kickoff_at=datetime(2026, 7, 19, 19, 30, tzinfo=timezone.utc),
        status="finished",
    )
    assert phase is MatchPhase.FINISHED
    patched = apply_live_edge_policy(
        phase=phase, decision="BUY", reason="stale_buy"
    )
    assert patched["decision"] == "PASS"
    assert patched["reason"].startswith("finished:")
    assert patched["signal_actionable"] is False
    assert phase_badge(phase) == "DONE"
