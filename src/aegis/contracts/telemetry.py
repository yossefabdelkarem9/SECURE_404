"""Telemetry contract emitted by every HAL adapter."""

from __future__ import annotations

from pydantic import Field

from .base import Frozen
from .geometry import Vec3

__all__ = ["Telemetry"]


class Telemetry(Frozen):
    """One telemetry sample for one drone.

    ``pos_enu`` and ``vel_enu`` are ``None`` when the platform has no
    position source (for example the indoor ESP32).  ``quat_wb`` is the
    body-to-world rotation as ``(x, y, z, w)`` in the ENU/FLU convention.
    """

    drone_id: str = Field(min_length=1)
    ts_mono: float = Field(ge=0.0)
    pos_enu: Vec3 | None
    vel_enu: Vec3 | None
    quat_wb: tuple[float, float, float, float]
    battery_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    battery_v: float | None = Field(default=None, ge=0.0)
    state: str = Field(min_length=1)
    link_rssi: float | None = None
    health: dict[str, bool]
