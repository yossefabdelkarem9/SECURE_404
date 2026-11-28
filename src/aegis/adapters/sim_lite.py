"""Sim-Lite drone adapter — a deterministic point-mass vehicle (§7.8).

Physics
-------
The vehicle is a point mass in local ENU.  A velocity controller produces a
desired velocity (position target or body velocity), a **first-order lag**
with time constant :data:`VELOCITY_LAG_S` turns it into acceleration, and the
acceleration magnitude is clamped to :data:`MAX_ACCEL_MS2`.  Position is
integrated at 20 Hz (:data:`MOTION_STEP_S`) by a background task, so the
vehicle keeps flying (and draining its battery) between commands.

Battery
-------
Drain comes from :class:`~aegis.planning.energy.EnergyModel` (spec §6.1):
hover/cruise power from the measured ``EnergySpec`` plus tow drag, never a
hard-coded percentage per second.

Towing
------
``start_tow`` adds a calibrated hydrodynamic drag ``F = c·v²``.  The steady
state is ``v = sqrt(0.7·T_max / c)``; that speed cap is applied while towing,
which is exactly the "added drag + reduced speed" of §7.8.  ``c`` is a
calibration constant, not an assumed physical law (spec §6.3).

Faults and failsafe
-------------------
:class:`~aegis.adapters.faults.FaultInjector` schedules link loss, battery
leaks, gusts and frame loss.  Independently of the orchestrator, a local
watchdog implements S-12: if no command or heartbeat arrives for
``failsafe_timeout_s`` while armed/airborne, the adapter publishes
``SAFETY_ACTION`` and performs RTL (or LAND when it has no position source).

Everything is driven by the injected :class:`~aegis.core.Clock`; two runs of
the same scenario produce the same event log.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
from collections.abc import AsyncIterator
from enum import StrEnum
from typing import Any

from aegis.contracts import (
    Ack,
    AckStatus,
    Capabilities,
    EnergySpec,
    Envelope,
    EventType,
    PositionSource,
    Telemetry,
    Vec3,
    make_envelope,
)
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus
from aegis.core.ids import Uuid7Factory
from aegis.core.safety_supervisor import SafetyLimits
from aegis.planning.energy import GRAVITY, EnergyModel

from .base_adapter import BaseDroneAdapter
from .faults import FaultInjector

__all__ = [
    "FAILSAFE_TIMEOUT_S",
    "MOTION_STEP_S",
    "SimDroneState",
    "SimLiteAdapter",
    "default_sim_capabilities",
    "rescue_sim_capabilities",
]

MOTION_STEP_S = 0.05
"""Integration step of the point-mass model (20 Hz, matches ``SIM_DT``)."""

TELEMETRY_PERIOD_S = 0.2
"""Default telemetry period: 5 Hz, the durable rate of ``EventStore``."""

TAKEOFF_SPEED_MS = 2.0
LAND_SPEED_MS = 1.5
MAX_ACCEL_MS2 = 4.0
VELOCITY_LAG_S = 0.4
"""First-order velocity lag: ``dv/dt = (v_desired - v) / tau``."""

APPROACH_TAU_S = 0.8
"""Braking profile: desired speed = ``distance / APPROACH_TAU_S``."""

POSITION_TOLERANCE_M = 0.02
BATTERY_FULL_V = 12.6

FAILSAFE_TIMEOUT_S = SafetyLimits().failsafe_timeout_s
"""S-12 local watchdog: seconds of orchestrator silence before RTL/LAND."""

FAILSAFE_POLL_S = 0.2
"""How often the local watchdog checks for silence."""

TOW_DRAG_COEFF = 1.3
"""Calibrated tow drag ``F = c·v²`` in N/(m/s)² (spec §6.3)."""

TOW_THRUST_MARGIN = 0.7
"""Towing may use at most 70 % of maximum thrust (30 % margin, §6.3)."""

SUPPORTED_COMMANDS = frozenset({"arm", "takeoff", "goto_local", "rtl", "land", "kill"})
"""Capabilities of the plain Sim-Lite scout."""

RESCUE_COMMANDS = SUPPORTED_COMMANDS | {"release_payload", "start_tow", "stop_tow"}
"""Extra capabilities of the rescue variant."""

_SCOUT_ENERGY = EnergySpec(
    e_cap_wh=90.0,
    soh=1.0,
    p_hover_w=180.0,
    p_cruise_w=210.0,
    v_cruise_ms=10.0,
    mass_empty_kg=1.2,
    mass_payload_kg=0.0,
    thrust_max_n=30.0,
    eta_prop=0.6,
)

_RESCUE_ENERGY = EnergySpec(
    e_cap_wh=120.0,
    soh=1.0,
    p_hover_w=240.0,
    p_cruise_w=275.0,
    v_cruise_ms=9.0,
    mass_empty_kg=1.6,
    mass_payload_kg=0.35,
    thrust_max_n=40.0,
    eta_prop=0.6,
)


class SimDroneState(StrEnum):
    """States reported in ``Telemetry.state`` and ``DRONE_STATE_CHANGED``."""

    DISCONNECTED = "DISCONNECTED"
    CONNECTED = "CONNECTED"
    ARMED = "ARMED"
    TAKEOFF = "TAKEOFF"
    HOVERING = "HOVERING"
    TRANSIT = "TRANSIT"
    RTL = "RTL"
    LANDING = "LANDING"
    LANDED = "LANDED"
    ON_SCENE = "ON_SCENE"
    DROPPING = "DROPPING"
    TOWING = "TOWING"
    FAULT = "FAULT"


class FlightMode(StrEnum):
    """What the physics loop is currently steering toward."""

    IDLE = "IDLE"
    POSITION = "POSITION"
    FREEFALL = "FREEFALL"


def default_sim_capabilities(
    max_speed_ms: float = 8.0,
    *,
    rescue: bool = False,
) -> Capabilities:
    """Return the honest capability set of a Sim-Lite vehicle.

    Sim-Lite knows its own position (``sim_truth``), so ``goto_local`` is
    genuinely supported.  The plain scout has no camera and no payload; the
    rescue variant adds a flotation payload and a tow hook, which is why it
    is heavier and slower.  Unsupported commands still raise
    ``UnsupportedCapability`` from the base class.
    """
    energy = _RESCUE_ENERGY if rescue else _SCOUT_ENERGY
    return Capabilities(
        position_source=PositionSource.SIM_TRUTH,
        has_gps=True,
        has_baro=True,
        has_optical_flow=False,
        has_tof=False,
        has_imu=True,
        camera=None,
        has_payload_drop=rescue,
        has_tow_hook=rescue,
        supports=RESCUE_COMMANDS if rescue else SUPPORTED_COMMANDS,
        max_speed_ms=max_speed_ms,
        energy=energy,
    )


def rescue_sim_capabilities(max_speed_ms: float = 10.0) -> Capabilities:
    """Convenience wrapper for the rescue variant."""
    return default_sim_capabilities(max_speed_ms, rescue=True)


class SimLiteAdapter(BaseDroneAdapter):
    """Deterministic point-mass drone for the Sim-Lite profile."""

    def __init__(
        self,
        drone_id: str,
        *,
        clock: Clock,
        bus: EventBus,
        mission_id: str | None = None,
        home_enu: tuple[float, float] = (0.0, 0.0),
        max_speed_ms: float = 8.0,
        telemetry_period_s: float = TELEMETRY_PERIOD_S,
        battery_pct: float = 100.0,
        rescue: bool = False,
        faults: FaultInjector | None = None,
        failsafe_timeout_s: float = FAILSAFE_TIMEOUT_S,
        tow_drag_coeff: float = TOW_DRAG_COEFF,
    ) -> None:
        if max_speed_ms <= 0:
            raise ValueError("max_speed_ms must be positive")
        if telemetry_period_s <= 0:
            raise ValueError("telemetry_period_s must be positive")
        if not 0.0 <= battery_pct <= 100.0:
            raise ValueError("battery_pct must be in [0, 100]")
        if failsafe_timeout_s < 0.0:
            raise ValueError("failsafe_timeout_s cannot be negative")
        if tow_drag_coeff <= 0.0:
            raise ValueError("tow_drag_coeff must be positive")

        capabilities = default_sim_capabilities(max_speed_ms, rescue=rescue)
        super().__init__(drone_id, capabilities, clock)
        self.mission_id = mission_id
        self._bus = bus
        self._ids = Uuid7Factory(clock, tag=drone_id)
        self._seq = 0

        energy = capabilities.energy
        if energy is None:  # pragma: no cover - construction guarantees it
            raise ValueError("Sim-Lite requires an EnergySpec")
        self._energy = EnergyModel(energy)
        self._thrust_max_n = energy.thrust_max_n
        self._tow_drag_coeff = tow_drag_coeff
        self._faults = FaultInjector() if faults is None else faults

        self._connected = False
        self._armed = False
        self._state = SimDroneState.DISCONNECTED
        self._home = home_enu
        self._pos: list[float] = [home_enu[0], home_enu[1], 0.0]
        self._vel: list[float] = [0.0, 0.0, 0.0]
        self._yaw = 0.0
        self._battery_pct = battery_pct
        self._max_speed_ms = max_speed_ms
        self._telemetry_period_s = telemetry_period_s

        self._mode = FlightMode.IDLE
        self._target: list[float] = [home_enu[0], home_enu[1], 0.0]
        self._target_speed_ms = max_speed_ms
        self._arrived = asyncio.Event()
        self._towing = False
        self._payload_released = False

        self._failsafe_timeout_s = failsafe_timeout_s
        self._last_contact_mono = 0.0
        self._command_in_flight = 0
        self._failsafe_triggered = False

        self._physics_task: asyncio.Task[None] | None = None
        self._telemetry_task: asyncio.Task[None] | None = None
        self._failsafe_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def state(self) -> SimDroneState:
        """Current vehicle state."""
        return self._state

    @property
    def is_connected(self) -> bool:
        """Whether the simulated link is up."""
        return self._connected

    @property
    def position_enu(self) -> tuple[float, float, float]:
        """Current position in local ENU metres."""
        return (self._pos[0], self._pos[1], self._pos[2])

    @property
    def velocity_enu(self) -> tuple[float, float, float]:
        """Current air-relative velocity in ENU metres per second."""
        return (self._vel[0], self._vel[1], self._vel[2])

    @property
    def battery_pct(self) -> float:
        """Remaining battery percentage."""
        return self._battery_pct

    @property
    def energy_model(self) -> EnergyModel:
        """The energy model used for battery drain."""
        return self._energy

    @property
    def is_towing(self) -> bool:
        """Whether a tow line is attached."""
        return self._towing

    @property
    def payload_released(self) -> bool:
        """Whether the flotation payload has been dropped."""
        return self._payload_released

    @property
    def frames_available(self) -> bool:
        """Whether camera frames are currently available (fault injection)."""
        return self._faults.frames_available(self.clock.now_mono())

    @property
    def tow_speed_cap_ms(self) -> float:
        """Steady-state towing speed from the thrust margin and tow drag."""
        return math.sqrt(TOW_THRUST_MARGIN * self._thrust_max_n / self._tow_drag_coeff)

    @property
    def effective_max_speed_ms(self) -> float:
        """Current speed limit (towing lowers it)."""
        return self._effective_max_speed()

    def tow_drag_n(self, speed_ms: float) -> float:
        """Calibrated tow drag at ``speed_ms``."""
        if not self._towing:
            return 0.0
        return self._tow_drag_coeff * speed_ms * speed_ms

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def connect(self) -> None:
        if self._connected:
            return
        self._connected = True
        self._last_contact_mono = self.clock.now_mono()
        self._failsafe_triggered = False
        await self._set_state(SimDroneState.CONNECTED)
        self._physics_task = asyncio.create_task(
            self._physics_loop(), name=f"aegis-simlite-{self.drone_id}-physics"
        )
        self._telemetry_task = asyncio.create_task(
            self._telemetry_loop(), name=f"aegis-simlite-{self.drone_id}-telemetry"
        )
        if self._failsafe_timeout_s > 0.0:
            self._failsafe_task = asyncio.create_task(
                self._failsafe_loop(), name=f"aegis-simlite-{self.drone_id}-failsafe"
            )

    async def disconnect(self) -> None:
        if not self._connected:
            return
        self._connected = False
        self._armed = False
        self._mode = FlightMode.IDLE
        self._arrived.set()
        for attribute in ("_physics_task", "_telemetry_task", "_failsafe_task"):
            task: asyncio.Task[None] | None = getattr(self, attribute)
            setattr(self, attribute, None)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await self._set_state(SimDroneState.DISCONNECTED)

    async def telemetry(self) -> AsyncIterator[Telemetry]:
        """Yield samples at ``telemetry_period_s`` while connected."""
        while self._connected:
            yield self.snapshot()
            await self.clock.sleep(self._telemetry_period_s)

    def snapshot(self) -> Telemetry:
        """Build one telemetry sample from the current vehicle state."""
        link_up = self._faults.link_available(self.clock.now_mono())
        return Telemetry(
            drone_id=self.drone_id,
            ts_mono=self.clock.now_mono(),
            pos_enu=Vec3(e=self._pos[0], n=self._pos[1], u=self._pos[2]),
            vel_enu=Vec3(e=self._vel[0], n=self._vel[1], u=self._vel[2]),
            quat_wb=self._quaternion(),
            battery_pct=self._battery_pct,
            battery_v=BATTERY_FULL_V * self._battery_pct / 100.0,
            state=str(self._state),
            link_rssi=-45.0 if link_up else -120.0,
            health={
                "imu": self.capabilities.has_imu,
                "gps": self.capabilities.has_gps,
                "baro": self.capabilities.has_baro,
            },
        )

    def heartbeat(self, at_mono: float | None = None) -> None:
        """Record orchestrator contact and re-arm the local failsafe (S-12)."""
        self._last_contact_mono = (
            self.clock.now_mono() if at_mono is None else at_mono
        )
        self._failsafe_triggered = False

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    async def arm(self, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("arm")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if self._armed:
            return self._ack(cid, AckStatus.OK, "already armed")
        self._armed = True
        await self._set_state(SimDroneState.ARMED, correlation_id=cid)
        return self._ack(cid, AckStatus.OK)

    async def takeoff(self, alt_m: float, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("takeoff")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if alt_m <= 0:
            return self._ack(cid, AckStatus.REJECTED, "alt_m must be positive")
        if not self._armed:
            return self._ack(
                cid, AckStatus.REJECTED, f"takeoff requires ARMED (state={self._state})"
            )
        if self._pos[2] > POSITION_TOLERANCE_M:
            return self._ack(cid, AckStatus.REJECTED, "already airborne")

        await self._set_state(SimDroneState.TAKEOFF, correlation_id=cid)
        await self._move_to(
            self._pos[0],
            self._pos[1],
            alt_m,
            speed=TAKEOFF_SPEED_MS,
        )
        await self._set_state(SimDroneState.HOVERING, correlation_id=cid)
        return self._ack(cid, AckStatus.OK)

    async def goto_local(
        self,
        e: float,
        n: float,
        u: float,
        yaw: float | None = None,
        *,
        command_id: str | None = None,
    ) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("goto_local")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if self._pos[2] <= POSITION_TOLERANCE_M:
            return self._ack(cid, AckStatus.REJECTED, "goto_local requires the drone airborne")
        if u <= 0:
            return self._ack(cid, AckStatus.REJECTED, "u must be positive")

        if yaw is not None:
            self._yaw = yaw
        await self._set_state(SimDroneState.TRANSIT, correlation_id=cid)
        await self._move_to(e, n, u, speed=self._effective_max_speed())
        await self._set_state(SimDroneState.HOVERING, correlation_id=cid)
        return self._ack(cid, AckStatus.OK)

    async def rtl(self, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("rtl")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")

        at_home = (
            math.dist((self._pos[0], self._pos[1]), self._home) <= POSITION_TOLERANCE_M
        )
        if at_home and self._pos[2] <= POSITION_TOLERANCE_M:
            await self._set_state(SimDroneState.LANDED, correlation_id=cid)
            return self._ack(cid, AckStatus.OK, "already at launch")

        await self._set_state(SimDroneState.RTL, correlation_id=cid)
        await self._move_to(
            self._home[0],
            self._home[1],
            self._pos[2],
            speed=self._effective_max_speed(),
        )
        await self._descend_and_disarm(cid)
        return self._ack(cid, AckStatus.OK)

    async def land(self, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("land")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if self._pos[2] <= POSITION_TOLERANCE_M:
            self._armed = False
            await self._set_state(SimDroneState.LANDED, correlation_id=cid)
            return self._ack(cid, AckStatus.OK, "already landed")

        await self._descend_and_disarm(cid)
        return self._ack(cid, AckStatus.OK)

    async def kill(self, *, command_id: str | None = None) -> Ack:
        """Cut the motors immediately (S-11: always allowed, no link needed)."""
        cid = self._resolve_command_id(command_id)
        self._require("kill")
        self._armed = False
        self._towing = False
        await self._set_state(SimDroneState.FAULT, correlation_id=cid)
        if self._pos[2] <= POSITION_TOLERANCE_M:
            return self._ack(cid, AckStatus.OK, "motors cut on the ground")
        self._mode = FlightMode.FREEFALL
        return self._ack(cid, AckStatus.OK, "motors cut")

    async def release_payload(self, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("release_payload")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if self._pos[2] <= POSITION_TOLERANCE_M:
            return self._ack(cid, AckStatus.REJECTED, "payload drop requires the drone airborne")
        if self._payload_released:
            return self._ack(cid, AckStatus.REJECTED, "payload already released")

        self._payload_released = True
        await self._set_state(SimDroneState.DROPPING, correlation_id=cid)
        await self._set_state(SimDroneState.HOVERING, correlation_id=cid)
        return self._ack(cid, AckStatus.OK)

    async def start_tow(self, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("start_tow")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if self._pos[2] <= POSITION_TOLERANCE_M:
            return self._ack(cid, AckStatus.REJECTED, "towing requires the drone airborne")
        if self._towing:
            return self._ack(cid, AckStatus.OK, "already towing")
        if not self._payload_released:
            return self._ack(
                cid, AckStatus.REJECTED, "release the flotation payload before towing"
            )

        self._towing = True
        await self._set_state(SimDroneState.TOWING, correlation_id=cid)
        return self._ack(
            cid,
            AckStatus.OK,
            f"towing at <= {self.tow_speed_cap_ms:.2f} m/s",
        )

    async def stop_tow(self, *, command_id: str | None = None) -> Ack:
        cid = self._resolve_command_id(command_id)
        self._require("stop_tow")
        if (lost := self._link_lost_ack(cid)) is not None:
            return lost
        if not self._connected:
            return self._ack(cid, AckStatus.REJECTED, "not connected")
        if not self._towing:
            return self._ack(cid, AckStatus.REJECTED, "not towing")

        self._towing = False
        await self._set_state(SimDroneState.HOVERING, correlation_id=cid)
        return self._ack(cid, AckStatus.OK)

    # ------------------------------------------------------------------
    # Internals — commands
    # ------------------------------------------------------------------
    def _resolve_command_id(self, command_id: str | None) -> str:
        """Refresh orchestrator contact on every command (feeds S-12)."""
        self._last_contact_mono = self.clock.now_mono()
        return super()._resolve_command_id(command_id)

    def _link_lost_ack(self, command_id: str) -> Ack | None:
        """Reject a command with ``TIMEOUT`` while a link-loss fault is active."""
        if self._faults.link_available(self.clock.now_mono()):
            return None
        return self._ack(command_id, AckStatus.TIMEOUT, "link lost (injected)")

    async def _move_to(
        self,
        target_e: float,
        target_n: float,
        target_u: float,
        *,
        speed: float,
    ) -> None:
        """Set a position target and wait until the physics loop arrives."""
        self._target = [target_e, target_n, target_u]
        self._target_speed_ms = max(0.05, speed)
        self._arrived.clear()
        self._mode = FlightMode.POSITION

        if self._distance_to_target() <= POSITION_TOLERANCE_M:
            self._snap_to_target()
            return

        self._command_in_flight += 1
        try:
            await self._arrived.wait()
        finally:
            self._command_in_flight -= 1
            # A finished movement proves the orchestrator was alive while it
            # ran; this keeps the local failsafe from firing between phases.
            self._last_contact_mono = self.clock.now_mono()

    async def _descend_and_disarm(self, command_id: str) -> None:
        await self._set_state(SimDroneState.LANDING, correlation_id=command_id)
        await self._move_to(
            self._pos[0],
            self._pos[1],
            0.0,
            speed=LAND_SPEED_MS,
        )
        self._armed = False
        await self._set_state(SimDroneState.LANDED, correlation_id=command_id)

    # ------------------------------------------------------------------
    # Internals — physics
    # ------------------------------------------------------------------
    async def _physics_loop(self) -> None:
        while True:
            await self.clock.sleep(MOTION_STEP_S)
            if not self._connected:
                return
            await self._integrate(MOTION_STEP_S)

    async def _integrate(self, dt: float) -> None:
        """One point-mass step: lag → accel limit → wind → position."""
        if self._mode is FlightMode.FREEFALL:
            self._vel[2] -= GRAVITY * dt
            self._pos[0] += self._vel[0] * dt
            self._pos[1] += self._vel[1] * dt
            self._pos[2] += self._vel[2] * dt
            if self._pos[2] <= 0.0:
                self._pos[2] = 0.0
                self._vel = [0.0, 0.0, 0.0]
                self._mode = FlightMode.IDLE
                await self._set_state(SimDroneState.LANDED)
            self._drain_battery(dt)
            return

        desired = self._desired_velocity()
        accel = [(desired[i] - self._vel[i]) / VELOCITY_LAG_S for i in range(3)]
        magnitude = math.sqrt(sum(component * component for component in accel))
        if magnitude > MAX_ACCEL_MS2:
            scale = MAX_ACCEL_MS2 / magnitude
            accel = [component * scale for component in accel]
        self._vel = [self._vel[i] + accel[i] * dt for i in range(3)]

        speed = math.sqrt(sum(component * component for component in self._vel))
        limit = self._effective_max_speed()
        if speed > limit:
            scale = limit / speed
            self._vel = [component * scale for component in self._vel]

        wind = self._faults.wind_enu(self.clock.now_mono())
        step = [(self._vel[i] + wind[i]) * dt for i in range(3)]

        if self._mode is FlightMode.POSITION:
            remaining = self._distance_to_target()
            step_length = math.sqrt(sum(component * component for component in step))
            if remaining <= POSITION_TOLERANCE_M or step_length >= remaining:
                self._snap_to_target()
            else:
                self._pos = [self._pos[i] + step[i] for i in range(3)]
        else:
            self._pos = [self._pos[i] + step[i] for i in range(3)]

        if self._pos[2] < 0.0:
            self._pos[2] = 0.0
        self._drain_battery(dt)

    def _desired_velocity(self) -> list[float]:
        if self._mode is FlightMode.POSITION:
            delta = [self._target[i] - self._pos[i] for i in range(3)]
            distance = math.sqrt(sum(component * component for component in delta))
            if distance <= POSITION_TOLERANCE_M:
                return [0.0, 0.0, 0.0]
            speed = min(self._target_speed_ms, distance / APPROACH_TAU_S)
            return [component / distance * speed for component in delta]
        return [0.0, 0.0, 0.0]

    def _distance_to_target(self) -> float:
        return math.dist(self._pos, self._target)

    def _snap_to_target(self) -> None:
        self._pos = list(self._target)
        self._vel = [0.0, 0.0, 0.0]
        self._mode = FlightMode.IDLE
        self._arrived.set()

    def _effective_max_speed(self) -> float:
        if not self._towing:
            return self._max_speed_ms
        return min(self._max_speed_ms, self.tow_speed_cap_ms)

    def _drain_battery(self, dt: float) -> None:
        if not (self._armed or self._pos[2] > POSITION_TOLERANCE_M):
            return
        speed = math.hypot(self._vel[0], self._vel[1])
        drain = self._energy.drain_pct(
            dt_s=dt,
            speed_ms=speed,
            extra_drag_n=self.tow_drag_n(speed),
        )
        drain += self._faults.battery_leak_pct_s(self.clock.now_mono()) * dt
        self._battery_pct = max(0.0, self._battery_pct - drain)

    def _quaternion(self) -> tuple[float, float, float, float]:
        """Body-to-world rotation as ``(x, y, z, w)`` for the current yaw."""
        half = self._yaw / 2.0
        return (0.0, 0.0, math.sin(half), math.cos(half))

    # ------------------------------------------------------------------
    # Internals — failsafe (S-12)
    # ------------------------------------------------------------------
    async def _failsafe_loop(self) -> None:
        while True:
            await self.clock.sleep(FAILSAFE_POLL_S)
            if not self._connected:
                return
            if self._command_in_flight > 0 or self._failsafe_triggered:
                continue
            airborne = self._pos[2] > POSITION_TOLERANCE_M
            if not (airborne or self._armed):
                continue
            if (
                self.clock.now_mono() - self._last_contact_mono
                < self._failsafe_timeout_s
            ):
                continue
            self._failsafe_triggered = True
            await self._local_failsafe()

    async def _local_failsafe(self) -> None:
        """Execute S-12 locally: RTL outdoors, LAND without a position source."""
        action = (
            "LAND"
            if self.capabilities.position_source is PositionSource.NONE
            else "RTL"
        )
        await self._emit(
            EventType.SAFETY_ACTION,
            {
                "rule": "S-12",
                "drone_id": self.drone_id,
                "action": action,
                "reason": "orchestrator heartbeat lost: local failsafe",
                "ts_mono": self.clock.now_mono(),
            },
        )
        if action == "RTL":
            await self.rtl()
        else:
            await self.land()

    # ------------------------------------------------------------------
    # Internals — events
    # ------------------------------------------------------------------
    async def _set_state(
        self,
        new_state: SimDroneState,
        *,
        correlation_id: str | None = None,
    ) -> None:
        if new_state is self._state:
            return
        previous = self._state
        self._state = new_state
        await self._emit(
            EventType.DRONE_STATE_CHANGED,
            {
                "drone_id": self.drone_id,
                "from": str(previous),
                "to": str(new_state),
            },
            correlation_id=correlation_id,
        )

    async def _telemetry_loop(self) -> None:
        """Publish telemetry at a fixed cadence without cumulative drift.

        The deadline is computed from the previous sample instead of sleeping
        a fixed period from "now", because the clock may already have moved a
        step forward while this task was not scheduled.  Samples are skipped
        (not delayed) while the link is injected as lost.
        """
        period = self._telemetry_period_s
        next_ts = self.clock.now_mono() + period
        while True:
            delay = next_ts - self.clock.now_mono()
            if delay > 0:
                await self.clock.sleep(delay)
            if not self._connected:
                return
            if self._faults.link_available(self.clock.now_mono()):
                await self._emit(
                    EventType.TELEMETRY, self.snapshot().model_dump(mode="json")
                )
            next_ts += period
            if next_ts <= self.clock.now_mono():
                next_ts = self.clock.now_mono() + period

    async def _emit(
        self,
        event_type: EventType,
        payload: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> Envelope:
        self._seq += 1
        envelope = make_envelope(
            event_id=self._ids.new(),
            seq=self._seq,
            ts_utc=self.clock.now_utc().isoformat(),
            ts_mono=self.clock.now_mono(),
            mission_id=self.mission_id,
            correlation_id=correlation_id,
            source=self.drone_id,
            event_type=event_type,
            payload=payload,
        )
        await self._bus.publish(envelope)
        return envelope
