"""Fleet-level contract enums."""

from __future__ import annotations

from enum import StrEnum

__all__ = ["DroneRole"]


class DroneRole(StrEnum):
    """Roles a fleet member can fill."""

    ROLE_SCOUT = "ROLE_SCOUT"
    ROLE_RESCUE = "ROLE_RESCUE"
    ROLE_SCOUT_INDOOR = "ROLE_SCOUT_INDOOR"
