"""Deterministic fault injection for the Sim-Lite world (spec §7.8).

Faults are *scheduled data*, not timers: each one has a start time, an
optional duration and a magnitude, and the adapter asks the injector about
"now" from its injected :class:`~aegis.core.Clock`.  Two runs with the same
schedule therefore fail at exactly the same virtual second.

Supported faults:

================  =========================================================
``link_loss``     telemetry stops and commands return ``AckStatus.TIMEOUT``
``battery_leak``  extra battery drain in percent per second
``gust``          sudden wind vector in ENU (magnitude m/s, direction deg)
``frame_loss``    camera frames are unavailable (perception task consumes it)
================  =========================================================
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

__all__ = ["Fault", "FaultInjector", "FaultKind"]


class FaultKind(StrEnum):
    """The fault types injected by the simulator."""

    LINK_LOSS = "link_loss"
    BATTERY_LEAK = "battery_leak"
    GUST = "gust"
    FRAME_LOSS = "frame_loss"


@dataclass(frozen=True, slots=True)
class Fault:
    """One scheduled fault window."""

    kind: FaultKind
    start_s: float = 0.0
    duration_s: float | None = None
    magnitude: float = 1.0
    direction_deg: float = 0.0

    def __post_init__(self) -> None:
        if self.start_s < 0.0:
            raise ValueError("start_s cannot be negative")
        if self.duration_s is not None and self.duration_s <= 0.0:
            raise ValueError("duration_s must be positive when set")
        if self.magnitude < 0.0:
            raise ValueError("magnitude cannot be negative")
        if self.kind is FaultKind.GUST and not 0.0 <= self.direction_deg < 360.0:
            raise ValueError("direction_deg must be in [0, 360)")

    def active_at(self, now_s: float) -> bool:
        """Whether the fault window contains ``now_s``."""
        if now_s < self.start_s:
            return False
        if self.duration_s is None:
            return True
        return now_s < self.start_s + self.duration_s

    @property
    def end_s(self) -> float | None:
        """Exclusive end of the window, or ``None`` when permanent."""
        if self.duration_s is None:
            return None
        return self.start_s + self.duration_s


class FaultInjector:
    """Answer questions about the active faults at a virtual instant."""

    def __init__(self, faults: Iterable[Fault] = ()) -> None:
        self._faults = tuple(
            sorted(faults, key=lambda fault: (fault.start_s, fault.kind.value))
        )

    @property
    def faults(self) -> tuple[Fault, ...]:
        """The scheduled faults, in deterministic order."""
        return self._faults

    def active(self, kind: FaultKind, now_s: float) -> Fault | None:
        """Return the strongest active fault of ``kind``, if any.

        "Strongest" is the largest ``magnitude``; ties keep the earliest
        scheduled fault, so overlapping windows stay deterministic.
        """
        candidates = [
            fault
            for fault in self._faults
            if fault.kind is kind and fault.active_at(now_s)
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda fault: (fault.magnitude, -fault.start_s))

    def is_active(self, kind: FaultKind, now_s: float) -> bool:
        """Whether any fault of ``kind`` is active."""
        return self.active(kind, now_s) is not None

    def link_available(self, now_s: float) -> bool:
        """``False`` while a link-loss fault is active."""
        return not self.is_active(FaultKind.LINK_LOSS, now_s)

    def frames_available(self, now_s: float) -> bool:
        """``False`` while a frame-loss fault is active."""
        return not self.is_active(FaultKind.FRAME_LOSS, now_s)

    def battery_leak_pct_s(self, now_s: float) -> float:
        """Total extra battery drain (percent per second) at ``now_s``."""
        return sum(
            fault.magnitude
            for fault in self._faults
            if fault.kind is FaultKind.BATTERY_LEAK and fault.active_at(now_s)
        )

    def wind_enu(self, now_s: float) -> tuple[float, float, float]:
        """Sum of active gust vectors in ENU metres per second."""
        east = 0.0
        north = 0.0
        for fault in self._faults:
            if fault.kind is not FaultKind.GUST or not fault.active_at(now_s):
                continue
            radians = math.radians(fault.direction_deg)
            east += fault.magnitude * math.cos(radians)
            north += fault.magnitude * math.sin(radians)
        return (east, north, 0.0)
