"""Single deterministic time source for AEGIS.

Only this module may call the OS clock (``time.monotonic``, ``datetime.now``)
or ``asyncio.sleep``.  Every other component receives a :class:`Clock` and
uses it for timestamps, durations and waiting, which makes simulation runs
reproducible and tests independent of wall-clock speed.
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

SIM_DT = 0.05
"""Fixed simulation step in seconds (20 Hz)."""

_EPS = 1e-9


@runtime_checkable
class Clock(Protocol):
    """Time interface injected into every AEGIS component.

    ``now_mono`` is the monotonic timeline used for durations, ordering and
    event ``ts_mono``.  ``now_utc`` is a timezone-aware UTC timestamp used for
    human-readable/report timestamps.  ``now`` is a compatibility alias for
    ``now_mono`` (spec §7.1).
    """

    def now_mono(self) -> float:
        """Return monotonic seconds."""
        ...

    def now_utc(self) -> datetime:
        """Return a timezone-aware UTC datetime."""
        ...

    def now(self) -> float:
        """Return monotonic seconds (alias for ``now_mono``)."""
        ...

    async def sleep(self, dt: float) -> None:
        """Wait for ``dt`` seconds according to this clock."""
        ...


class RealClock:
    """Wall-clock implementation for production and real hardware."""

    def now_mono(self) -> float:
        return time.monotonic()

    def now_utc(self) -> datetime:
        return datetime.now(UTC)

    def now(self) -> float:
        return self.now_mono()

    async def sleep(self, dt: float) -> None:
        if dt > 0:
            await asyncio.sleep(dt)


class SimClock:
    """Deterministic virtual clock driven only by :meth:`sleep`.

    Time advances in fixed ``dt`` steps (default :data:`SIM_DT` = 0.05 s).
    ``sleep(dt)`` requests ``dt * time_scale`` virtual seconds and rounds the
    deadline up to the next fixed step.  No wall-clock API is consulted, so
    two runs with the same sleep sequence produce exactly the same timestamps.

    A single internal driver task advances the clock and wakes every sleeper
    whose deadline is due.  This lets several concurrent tasks sleep on
    different deadlines without any of them controlling the clock directly.
    """

    def __init__(
        self,
        time_scale: float = 1.0,
        *,
        start_mono: float = 0.0,
        start_utc: datetime | None = None,
        dt: float = SIM_DT,
    ) -> None:
        if time_scale <= 0:
            raise ValueError("time_scale must be positive")
        if dt <= 0:
            raise ValueError("dt must be positive")
        if start_mono < 0:
            raise ValueError("start_mono must be non-negative")
        steps = start_mono / dt
        if not math.isclose(steps, round(steps), abs_tol=1e-9):
            raise ValueError("start_mono must be a multiple of dt")

        epoch = (
            start_utc
            if start_utc is not None
            else datetime(1970, 1, 1, tzinfo=UTC)
        )
        if epoch.tzinfo is None:
            raise ValueError("start_utc must be timezone-aware")

        self._time_scale = float(time_scale)
        self._dt = float(dt)
        self._now = float(start_mono)
        self._epoch_utc = epoch.astimezone(UTC)
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []
        self._driver: asyncio.Task[None] | None = None

    @property
    def time_scale(self) -> float:
        """Virtual seconds advanced per requested second."""
        return self._time_scale

    @property
    def step_s(self) -> float:
        """Fixed simulation step in seconds."""
        return self._dt

    def now_mono(self) -> float:
        return self._now

    def now_utc(self) -> datetime:
        return self._epoch_utc + timedelta(seconds=self._now)

    def now(self) -> float:
        return self._now

    async def sleep(self, dt: float) -> None:
        """Advance virtual time to the next fixed step at or after ``dt``."""
        if dt <= 0:
            return

        target = self._quantize(self._now + dt * self._time_scale)
        if target <= self._now + _EPS:
            return

        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        self._waiters.append((target, future))
        if self._driver is None or self._driver.done():
            self._driver = loop.create_task(self._drive(), name="aegis-sim-clock")
        await future

    def _quantize(self, value: float) -> float:
        steps = math.ceil(value / self._dt - 1e-9)
        return round(max(steps, 0) * self._dt, 10)

    async def _drive(self) -> None:
        try:
            while True:
                pending = [
                    (target, future)
                    for target, future in self._waiters
                    if not future.done()
                ]
                self._waiters = pending
                if not pending:
                    return

                target = min(target for target, _ in pending)
                while self._now + _EPS < target:
                    self._now = round(self._now + self._dt, 10)
                    self._wake_due()
                    await asyncio.sleep(0)

                self._wake_due()
                await asyncio.sleep(0)
        finally:
            self._driver = None
            for _, future in self._waiters:
                if not future.done():
                    future.cancel()
            self._waiters.clear()

    def _wake_due(self) -> None:
        remaining: list[tuple[float, asyncio.Future[None]]] = []
        for target, future in self._waiters:
            if target <= self._now + _EPS:
                if not future.done():
                    future.set_result(None)
            else:
                remaining.append((target, future))
        self._waiters = remaining
