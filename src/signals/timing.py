"""Entry-timing windows for paper research (M7-R1).

Modes
-----
* ``first_signal`` — enter on the first pre-kickoff snapshot that clears the
  entry threshold (legacy M5 default). Optional hour bounds still apply.
* ``always_late`` — only consider the last pre-kickoff snapshot per ticker
  (enter-at-T−ε baseline).
* ``window`` — same as first_signal but requires both min/max hours bounds.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

EntryTimingMode = Literal["first_signal", "always_late", "window"]


@dataclass(frozen=True)
class EntryTimingPolicy:
    mode: EntryTimingMode = "first_signal"
    min_hours_to_kickoff: float | None = None
    max_hours_to_kickoff: float | None = None

    def __post_init__(self) -> None:
        if self.mode == "window":
            if self.min_hours_to_kickoff is None or self.max_hours_to_kickoff is None:
                raise ValueError("window mode requires min_hours_to_kickoff and max_hours_to_kickoff")
        for label, value in (
            ("min_hours_to_kickoff", self.min_hours_to_kickoff),
            ("max_hours_to_kickoff", self.max_hours_to_kickoff),
        ):
            if value is not None and value < 0:
                raise ValueError(f"{label} must be >= 0")
        if (
            self.min_hours_to_kickoff is not None
            and self.max_hours_to_kickoff is not None
            and self.min_hours_to_kickoff > self.max_hours_to_kickoff
        ):
            raise ValueError("min_hours_to_kickoff must be <= max_hours_to_kickoff")

    @classmethod
    def from_settings(cls, settings: object) -> EntryTimingPolicy:
        mode = str(getattr(settings, "signal_entry_timing_mode", "first_signal"))
        min_h = getattr(settings, "signal_entry_min_hours_to_kickoff", None)
        max_h = getattr(settings, "signal_entry_max_hours_to_kickoff", None)
        return cls(
            mode=mode,  # type: ignore[arg-type]
            min_hours_to_kickoff=None if min_h is None else float(min_h),
            max_hours_to_kickoff=None if max_h is None else float(max_h),
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "min_hours_to_kickoff": self.min_hours_to_kickoff,
            "max_hours_to_kickoff": self.max_hours_to_kickoff,
        }

    def hours_to_kickoff(self, *, observed_at: datetime, kickoff_at: datetime) -> float:
        return (_as_utc(kickoff_at) - _as_utc(observed_at)).total_seconds() / 3600.0

    def within_hour_bounds(
        self, *, observed_at: datetime, kickoff_at: datetime
    ) -> bool:
        hours = self.hours_to_kickoff(observed_at=observed_at, kickoff_at=kickoff_at)
        if hours < 0:
            return False
        if self.min_hours_to_kickoff is not None and hours < self.min_hours_to_kickoff:
            return False
        if self.max_hours_to_kickoff is not None and hours > self.max_hours_to_kickoff:
            return False
        return True

    def allows_entry_at(
        self,
        *,
        observed_at: datetime,
        kickoff_at: datetime,
        is_last_prekickoff_snapshot: bool,
    ) -> bool:
        """Return True when this observation may be considered for entry."""
        if not self.within_hour_bounds(observed_at=observed_at, kickoff_at=kickoff_at):
            return False
        if self.mode == "always_late":
            return is_last_prekickoff_snapshot
        return True


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)
