"""Streamlit live odds board — favorable BUY first; display-only (T9-5/T9-7).

Launch: ``uv run python -m tennis.display`` (port 8010).
No order buttons. ``tennis_live_orders`` is never enabled here.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

import streamlit as st

from settings import load_settings
from tennis.display.refresh import (
    DEFAULT_REFRESH_SECONDS,
    available_models,
    refresh_board,
)
from tennis.models.registry import default_model_version
from tennis.signals.live_edge_policy import phase_badge
from tennis.signals.report import TennisBoardRow

st.set_page_config(
    page_title="Tennis live odds",
    page_icon="🎾",
    layout="wide",
)


def _supabase_client():
    from supabase import create_client

    settings = load_settings()
    return create_client(
        settings.supabase_url,
        settings.supabase_secret_key.get_secret_value(),
    ), settings


def _fmt_prob(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}"


def _fmt_edge(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.3f}"


def _scores_label(set_scores: object | None) -> str:
    if set_scores is None:
        return "—"
    if isinstance(set_scores, str):
        return set_scores
    try:
        return json.dumps(set_scores, separators=(",", ":"))
    except TypeError:
        return str(set_scores)


def _row_dict(row: TennisBoardRow) -> dict[str, Any]:
    badge = phase_badge(row.policy_phase or "pre_kickoff")
    return {
        "phase": badge,
        "decision": row.decision,
        "players": f"{row.player_a} vs {row.player_b}",
        "kickoff": row.kickoff_at,
        "status": row.status or "—",
        "set_scores": _scores_label(row.set_scores),
        "side": row.contract_outcome,
        "ticker": row.market_ticker or "—",
        "model_P": _fmt_prob(row.model_probability),
        "break_even": _fmt_prob(row.break_even),
        "live_BE": _fmt_prob(row.live_break_even),
        "edge": _fmt_edge(row.edge),
        "c_edge": _fmt_edge(row.conservative_edge),
        "reason": row.reason,
        "quote_as_of": row.snapshot_observed_at or "—",
    }


def _partition(
    rows: list[TennisBoardRow],
) -> tuple[list[TennisBoardRow], list[TennisBoardRow], list[TennisBoardRow]]:
    buys = [r for r in rows if r.decision == "BUY"]
    watches = [r for r in rows if r.decision == "WATCH"]
    passes = [r for r in rows if r.decision == "PASS"]
    buys.sort(key=lambda r: float(r.conservative_edge or -999), reverse=True)
    return buys, watches, passes


def _render_section(title: str, rows: list[TennisBoardRow], *, expanded: bool) -> None:
    with st.expander(f"{title} ({len(rows)})", expanded=expanded):
        if not rows:
            st.caption("No rows.")
            return
        st.dataframe(
            [_row_dict(r) for r in rows],
            width="stretch",
            hide_index=True,
        )


def _render_board_result(result: Any) -> None:
    board = result.board
    payload = board.to_payload()
    meta1, meta2, meta3, meta4 = st.columns(4)
    meta1.metric("BUY", payload["buy_count"])
    meta2.metric("WATCH", payload["watch_count"])
    meta3.metric("PASS", payload["pass_count"])
    meta4.metric("Train finished", board.finished_train)

    st.caption(
        f"model={result.model_version} · "
        f"board_as_of={board.board_computed_at.isoformat()} · "
        f"quotes_as_of={board.quotes_as_of.isoformat() if board.quotes_as_of else '—'} · "
        f"scores_as_of={board.scores_as_of.isoformat() if board.scores_as_of else '—'} · "
        f"refreshed_at={result.refreshed_at.isoformat()}"
    )
    if result.snapshot_summary and result.snapshot_summary.get("error"):
        st.warning(f"Snapshot refresh: {result.snapshot_summary['error']}")
    elif result.snapshot_summary:
        st.caption(
            "snapshots_appended="
            f"{result.snapshot_summary.get('snapshots_appended')} "
            f"failed={len(result.snapshot_summary.get('failed_tickers') or [])}"
        )

    buys, watches, passes = _partition(board.rows)
    _render_section("BUY — favorable", buys, expanded=True)
    _render_section("WATCH — in-play (informational)", watches, expanded=True)
    _render_section("PASS — secondary", passes, expanded=False)

    if result.compare_board is not None:
        st.subheader(f"Side-by-side: {result.compare_model_version}")
        cb = result.compare_board
        cp = cb.to_payload()
        st.caption(
            f"compare model={result.compare_model_version} · "
            f"BUY={cp['buy_count']} WATCH={cp['watch_count']} PASS={cp['pass_count']}"
        )
        c_buys, c_watches, c_passes = _partition(cb.rows)
        _render_section("Compare BUY", c_buys, expanded=True)
        _render_section("Compare WATCH", c_watches, expanded=False)
        _render_section("Compare PASS", c_passes, expanded=False)


def main() -> None:
    st.title("Tennis live odds")
    st.caption(
        "Display-only board — BUY is an EntryPolicy indicator, not a trade command. "
        "No order UI. tennis_live_orders stays false."
    )

    models = available_models()
    default = default_model_version()
    default_idx = models.index(default) if default in models else 0

    col_a, col_b, col_c, col_d = st.columns([2, 2, 1, 1])
    with col_a:
        model_version = st.selectbox(
            "Model",
            options=models,
            index=default_idx,
            help="Registered BinaryMatchModel versions (T9-3 / T9-7).",
        )
    with col_b:
        compare_options = ["(none)"] + [m for m in models if m != model_version]
        compare_choice = st.selectbox(
            "Compare side-by-side",
            options=compare_options,
            index=0,
            help="Optional second model; same edge math, different P.",
        )
        compare_model = None if compare_choice == "(none)" else compare_choice
    with col_c:
        refresh_sec = st.number_input(
            "Refresh (s)",
            min_value=15,
            max_value=60,
            value=DEFAULT_REFRESH_SECONDS,
            step=5,
            help="Used when Auto-refresh is on (page meta-refresh).",
        )
    with col_d:
        pull_snapshots = st.checkbox(
            "Pull Kalshi snaps",
            value=False,
            help="Off by default — DB board paints fast; enable to refresh quotes.",
        )
        refresh_slate = st.checkbox("Refresh slate", value=False)
        auto = st.checkbox(
            "Auto-refresh",
            value=False,
            help="Meta-refresh the page every Refresh(s). Off by default so assemble can finish.",
        )

    today_override = st.text_input(
        "Freeze today UTC (YYYY-MM-DD, blank = now)",
        value="",
        help="Useful for replay / tests.",
    )
    today: date | None = None
    if today_override.strip():
        today = date.fromisoformat(today_override.strip())

    try:
        client, settings = _supabase_client()
    except Exception as exc:  # noqa: BLE001
        st.error(f"Cannot load settings / Supabase client ({type(exc).__name__}).")
        st.stop()

    live_flag = bool(settings.tennis_live_orders)
    if live_flag:
        st.error(
            f"tennis_live_orders={live_flag} — refusing actionable framing "
            "(T-M9 requires false)."
        )
    else:
        st.success("tennis_live_orders=false ✓ display-only")

    try:
        with st.spinner("Assembling board…"):
            result = refresh_board(
                settings=settings,
                client=client,
                model_version=model_version,
                compare_model_version=compare_model,
                today=today,
                refresh_snapshots=pull_snapshots,
                refresh_slate=refresh_slate,
            )
    except Exception as exc:  # noqa: BLE001
        st.error(f"Board refresh failed ({type(exc).__name__}): {exc}")
        st.stop()

    _render_board_result(result)
    st.divider()
    st.caption(
        f"Generated {datetime.now(timezone.utc).isoformat()} · "
        "No match clock (status + set_scores only) · No execute / order buttons."
    )

    if auto:
        # Lightweight page reload — avoids Streamlit fragment + long Kalshi hang.
        st.markdown(
            f'<meta http-equiv="refresh" content="{int(refresh_sec)}">',
            unsafe_allow_html=True,
        )
        st.caption(
            f"Auto-refresh: page reloads every {int(refresh_sec)}s. "
            "Enable **Pull Kalshi snaps** to refresh quotes on each load."
        )


main()
