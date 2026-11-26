"""Contract-level exceptions."""

from __future__ import annotations

__all__ = ["UnsupportedCapability"]


class UnsupportedCapability(Exception):  # noqa: N818 - name mandated by spec §7.7
    """Raised when an adapter is asked for a capability it does not declare.

    Adapters must never silently no-op or return a fake success: the HAL is
    honest about what the hardware can actually do.
    """

    def __init__(self, drone_id: str, capability: str) -> None:
        self.drone_id = drone_id
        self.capability = capability
        super().__init__(
            f"Drone {drone_id!r} does not declare capability {capability!r}"
        )
