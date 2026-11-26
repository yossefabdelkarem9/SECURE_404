"""Hardware Abstraction Layer (HAL) base contract — spec §7.7.

Every platform (Sim-Lite, ESP32, MAVLink) implements this interface so the
orchestrator never talks to hardware directly.  Two rules keep the HAL
honest:

1. **Declared capabilities only.** A subclass lists what it really supports
   in ``capabilities.supports``; anything else raises
   :class:`~aegis.contracts.UnsupportedCapability`.  No silent no-ops and no
   fake ``OK`` acknowledgements.
2. **Every command returns an :class:`Ack`** carrying ``command_id``,
   ``status`` and ``ts_mono``, so the orchestrator can log ``COMMAND_SENT``
   and ``COMMAND_ACKED`` around the same correlation id.

The optional commands (``set_velocity_body``, ``release_payload``, ``kill``,
…) have concrete defaults that raise, so a new adapter only overrides what
its hardware can actually do.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from aegis.contracts import (
    Ack,
    AckStatus,
    Capabilities,
    Telemetry,
    UnsupportedCapability,
)
from aegis.core.clock import Clock

__all__ = ["BaseDroneAdapter"]


class BaseDroneAdapter(ABC):
    """Abstract drone adapter shared by every platform.

    ``drone_id`` identifies the vehicle on the bus, ``capabilities`` is the
    honest description used by ``PlanValidator`` (V-05) and by
    :meth:`_require`, and ``clock`` is the only time source allowed here.
    ``mission_id`` is bound by the orchestrator before a run so every event
    this adapter emits can be grouped with its mission.
    """

    drone_id: str
    capabilities: Capabilities
    mission_id: str | None
    clock: Clock

    def __init__(
        self,
        drone_id: str,
        capabilities: Capabilities,
        clock: Clock,
    ) -> None:
        if not drone_id.strip():
            raise ValueError("drone_id must be a non-empty string")
        self.drone_id = drone_id
        self.capabilities = capabilities
        self.clock = clock
        self.mission_id = None
        self._command_seq = 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    @abstractmethod
    async def connect(self) -> None:
        """Open the link and start the telemetry stream."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close the link and stop the telemetry stream (idempotent)."""

    @abstractmethod
    def telemetry(self) -> AsyncIterator[Telemetry]:
        """Yield telemetry samples at the platform rate.

        The frame stream (``frames()`` in §7.7) is intentionally absent: the
        ``Frame`` contract belongs to the perception task, and inventing a
        placeholder here would leak an unvalidated type into the HAL.
        """

    # ------------------------------------------------------------------
    # Commands implemented by the walking skeleton
    # ------------------------------------------------------------------
    @abstractmethod
    async def arm(self, *, command_id: str | None = None) -> Ack:
        """Arm the motors.  Rejected when the link is down."""

    @abstractmethod
    async def takeoff(self, alt_m: float, *, command_id: str | None = None) -> Ack:
        """Climb to ``alt_m`` above the launch point and hover."""

    @abstractmethod
    async def goto_local(
        self,
        e: float,
        n: float,
        u: float,
        yaw: float | None = None,
        *,
        command_id: str | None = None,
    ) -> Ack:
        """Fly to a local ENU waypoint (metres, world frame)."""

    @abstractmethod
    async def rtl(self, *, command_id: str | None = None) -> Ack:
        """Return to launch and land."""

    @abstractmethod
    async def land(self, *, command_id: str | None = None) -> Ack:
        """Descend to the ground and disarm."""

    # ------------------------------------------------------------------
    # Optional capabilities: honest defaults
    # ------------------------------------------------------------------
    async def set_velocity_body(
        self,
        vx: float,
        vy: float,
        vz: float,
        yaw_rate: float,
        *,
        command_id: str | None = None,
    ) -> Ack:
        """Body-frame velocity setpoint in FLU (not available by default)."""
        raise UnsupportedCapability(self.drone_id, "velocity_body")

    async def set_attitude_target(
        self,
        roll: float,
        pitch: float,
        yaw_rate: float,
        thrust: float,
        *,
        command_id: str | None = None,
    ) -> Ack:
        """Attitude/thrust setpoint (not available by default)."""
        raise UnsupportedCapability(self.drone_id, "attitude_target")

    async def release_payload(self, *, command_id: str | None = None) -> Ack:
        """Drop the flotation payload (irreversible; approval required)."""
        raise UnsupportedCapability(self.drone_id, "release_payload")

    async def start_tow(self, *, command_id: str | None = None) -> Ack:
        """Start towing (irreversible; approval required)."""
        raise UnsupportedCapability(self.drone_id, "start_tow")

    async def stop_tow(self, *, command_id: str | None = None) -> Ack:
        """Stop towing and release the line."""
        raise UnsupportedCapability(self.drone_id, "stop_tow")

    async def kill(self, *, command_id: str | None = None) -> Ack:
        """Cut the motors immediately (safety action)."""
        raise UnsupportedCapability(self.drone_id, "kill")

    # ------------------------------------------------------------------
    # Helpers for subclasses
    # ------------------------------------------------------------------
    def _require(self, capability: str) -> None:
        """Raise if ``capability`` was not declared in ``supports``."""
        if capability not in self.capabilities.supports:
            raise UnsupportedCapability(self.drone_id, capability)

    def _resolve_command_id(self, command_id: str | None) -> str:
        """Return the caller's id or mint a local one.

        The orchestrator passes its own id so ``COMMAND_SENT`` and
        ``COMMAND_ACKED`` correlate exactly; standalone calls (tests, manual
        tools) get a deterministic local id instead.
        """
        if command_id is not None:
            if not command_id.strip():
                raise ValueError("command_id must be a non-empty string")
            return command_id
        self._command_seq += 1
        return f"{self.drone_id}-cmd-{self._command_seq:04d}"

    def _ack(
        self,
        command_id: str,
        status: AckStatus,
        reason: str | None = None,
    ) -> Ack:
        """Build an :class:`Ack` stamped with this clock."""
        return Ack(
            command_id=command_id,
            drone_id=self.drone_id,
            status=status,
            reason=reason,
            ts_mono=self.clock.now_mono(),
        )
