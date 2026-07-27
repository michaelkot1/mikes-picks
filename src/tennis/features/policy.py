"""Retirement / walkover handling for tennis features and Elo (T2-5).

Policy (owner default for T-M2):
* Persist ``is_retirement`` / ``is_walkover`` flags on ``tennis_matches``.
* Exclude retirement and walkover matches from:
  - career Elo rating updates
  - recent-form win-rate denominators
  - H2H win counts / rates
  - set-win-rate denominators
* Rest days still use the prior match start time even if that match retired
  or was a walkover (the player was scheduled / appeared).

Knowable-before-start note: retirement is an outcome of the match itself and
must never appear as a pre-match input feature for that same fixture.
"""

from __future__ import annotations

FINISHED_STATUSES = frozenset(
    {
        "completed",
        "finished",
        "closed",
        "ended",
        "retired",
        "walkover",
        "walk over",
        "w/o",
    }
)


def counts_for_form_and_elo(
    *,
    status: str,
    is_retirement: bool,
    is_walkover: bool,
    winner_player_id: str | None,
) -> bool:
    """True when a finished match may update Elo / form / H2H / set-win rates."""
    if is_retirement or is_walkover:
        return False
    if status.strip().lower() not in FINISHED_STATUSES:
        return False
    return winner_player_id is not None


def is_finished_status(status: str) -> bool:
    return status.strip().lower() in FINISHED_STATUSES
