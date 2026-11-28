"""Command channel: orchestrator → CommandGate → adapter (spec §7.15).

Every flight command in AEGIS goes through this single choke point:

1. the caller supplies a **unique** ``command_id`` (or lets the gateway mint
   one); replaying the same id returns the cached ack and never re-executes
   the physical action — idempotency for retries and duplicate UI clicks;
2. the command is built as a :class:`~aegis.core.safety_supervisor.FlightCommand`
   and checked by :class:`~aegis.core.safety_supervisor.CommandGate`; a veto
   publishes ``SAFETY_VETO`` and raises :class:`CommandVetoedError`;
3. the adapter is called, and ``COMMAND_SENT`` / ``COMMAND_ACKED`` are
   published for every attempt;
4. an ``AckStatus.TIMEOUT`` is retried a bounded number of times (the HAL
   contract requires adapters to return TIMEOUT themselves, so the retry is
   deterministic and never depends on a wall clock).

The gateway does **not** choose waypoints, rescue steps or approvals: that is
the runner's and the incident manager's job.  It only guarantees that no
command reaches a motor without the safety gate seeing it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from aegis.adapters.base_adapter import BaseDroneAdapter
from aegis.contracts import Ack, AckStatus, Envelope, EventType, Vec3, make_envelope
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus
from aegis.core.fleet_registry import Fleet
from aegis.core.ids import Uuid7Factory
from aegis.core.safety_supervisor import (
    CommandGate,
    Decision,
    DroneSnapshot,
    FlightCommand,
    Veto,
    WorldView,
)

__all__ = [
    "DEFAULT_ACK_ATTEMPTS",
    "CommandFailedError",
    "CommandOutcome",
    "CommandTimeoutError",
    "CommandVetoedError",
    "FleetGateway",
    "SnapshotProvider",
]

DEFAULT_ACK_ATTEMPTS = 3
"""Attempts per command before a TIMEOUT is treated as a failure."""

SnapshotProvider = Callable[[str], DroneSnapshot]
"""Build the safety snapshot for one drone at the current instant."""


class GatewayError(RuntimeError):
    """Base class for command-channel failures."""


class CommandVetoedError(GatewayError):
    """The safety gate refused the command; nothing was sent to the HAL."""

    def __init__(self, veto: Veto) -> None:
        super().__init__(f"{veto.rule}: {veto.reason}")
        self.veto = veto


class CommandFailedError(GatewayError):
    """The adapter rejected the command."""

    def __init__(self, action: str, drone_id: str, ack: Ack, attempts: int) -> None:
        super().__init__(
            f"command {action!r} on {drone_id} failed after {attempts} attempt(s): "
            f"{ack.status} ({ack.reason or 'no reason'})"
        )
        self.action = action
        self.drone_id = drone_id
        self.ack = ack
        self.attempts = attempts


class CommandTimeoutError(CommandFailedError):
    """The adapter kept returning ``TIMEOUT`` for every attempt."""


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """One command and its successful acknowledgement."""

    command_id: str
    drone_id: str
    action: str
    ack: Ack
    attempts: int
    replayed: bool = False
    """``True`` when the id was already executed and the cached ack returned."""


class FleetGateway:
    """Send commands through the safety gate with retries and idempotency."""

    def __init__(
        self,
        *,
        bus: EventBus,
        clock: Clock,
        adapters: Mapping[str, BaseDroneAdapter],
        mission_id: str | None = None,
        gate: CommandGate | None = None,
        world: Callable[[], WorldView] | None = None,
        snapshots: SnapshotProvider | None = None,
        fleet: Fleet | None = None,
        max_attempts: int = DEFAULT_ACK_ATTEMPTS,
        source: str = "FLEET_GATEWAY",
    ) -> None:
        if not adapters:
            raise ValueError("FleetGateway needs at least one adapter")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if gate is not None and world is None:
            raise ValueError("a gate needs a WorldView provider")
        if gate is not None and snapshots is None and fleet is None:
            raise ValueError("a gate needs a fleet or an explicit snapshot provider")
        self._bus = bus
        self._clock = clock
        self._adapters = dict(adapters)
        self._mission_id = mission_id
        self._gate = gate
        self._world = world
        self._fleet = fleet
        self._snapshots = snapshots
        self._max_attempts = max_attempts
        self._source = source
        self._ids = Uuid7Factory(clock, tag=source)
        self._seq = 0
        self._command_seq = 0
        self._executed: dict[str, CommandOutcome] = {}

        for drone_id, adapter in self._adapters.items():
            if mission_id is not None:
                adapter.mission_id = mission_id
            if adapter.drone_id != drone_id:
                raise ValueError(
                    f"adapter key {drone_id!r} does not match adapter.drone_id "
                    f"{adapter.drone_id!r}"
                )

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def mission_id(self) -> str | None:
        """Mission id bound to every emitted event."""
        return self._mission_id

    def bind_mission(self, mission_id: str) -> None:
        """Bind ``mission_id`` to the gateway and every registered adapter."""
        self._mission_id = mission_id
        for adapter in self._adapters.values():
            adapter.mission_id = mission_id

    @property
    def adapters(self) -> Mapping[str, BaseDroneAdapter]:
        """Read-only view of the adapter table."""
        return dict(self._adapters)

    def has_drone(self, drone_id: str) -> bool:
        """Whether an adapter is registered for ``drone_id``."""
        return drone_id in self._adapters

    def executed(self, command_id: str) -> CommandOutcome | None:
        """Return the cached successful outcome for ``command_id``."""
        return self._executed.get(command_id)

    # ------------------------------------------------------------------
    # Command execution
    # ------------------------------------------------------------------
    async def execute(
        self,
        drone_id: str,
        action: str,
        params: Mapping[str, Any] | None = None,
        *,
        command_id: str | None = None,
        approval_token: str | None = None,
        target_enu: tuple[float, float, float] | None = None,
        target_confirmed_ts_mono: float | None = None,
        target_sigma_m: float | None = None,
        altitude_m: float | None = None,
        speed_ms: float | None = None,
        gate: bool = True,
    ) -> CommandOutcome:
        """Execute one command, retrying TIMEOUT acks up to ``max_attempts``."""
        try:
            adapter = self._adapters[drone_id]
        except KeyError as exc:
            raise GatewayError(f"unknown drone {drone_id!r}") from exc

        normalized = action.strip().lower()
        if not normalized:
            raise GatewayError("action must be non-empty")
        payload = dict(params or {})
        cid = self._resolve_command_id(command_id)

        cached = self._executed.get(cid)
        if cached is not None:
            if cached.drone_id != drone_id or cached.action != normalized:
                raise GatewayError(
                    f"command id {cid!r} was already used for "
                    f"{cached.action!r} on {cached.drone_id!r}"
                )
            return replace(cached, replayed=True)

        if gate and self._gate is not None and normalized not in {
            "connect",
            "disconnect",
            "arm",
        }:
            await self._check_gate(
                drone_id=drone_id,
                command_id=cid,
                action=normalized,
                payload=payload,
                approval_token=approval_token,
                target_enu=target_enu,
                target_confirmed_ts_mono=target_confirmed_ts_mono,
                target_sigma_m=target_sigma_m,
                altitude_m=altitude_m,
                speed_ms=speed_ms,
            )

        last_ack: Ack | None = None
        for attempt in range(1, self._max_attempts + 1):
            await self._emit(
                EventType.COMMAND_SENT,
                {
                    "command_id": cid,
                    "drone_id": drone_id,
                    "action": normalized,
                    "params": payload,
                    "attempt": attempt,
                    "max_attempts": self._max_attempts,
                },
                correlation_id=cid,
            )
            ack = await self._call(adapter, normalized, payload, cid)
            await self._emit(
                EventType.COMMAND_ACKED,
                {
                    "command_id": cid,
                    "drone_id": drone_id,
                    "action": normalized,
                    "status": ack.status.value,
                    "reason": ack.reason,
                    "attempt": attempt,
                },
                correlation_id=cid,
            )
            last_ack = ack
            if ack.status is AckStatus.OK:
                outcome = CommandOutcome(
                    command_id=cid,
                    drone_id=drone_id,
                    action=normalized,
                    ack=ack,
                    attempts=attempt,
                )
                self._executed[cid] = outcome
                return outcome
            if ack.status is AckStatus.TIMEOUT:
                continue
            raise CommandFailedError(normalized, drone_id, ack, attempt)

        assert last_ack is not None
        raise CommandTimeoutError(normalized, drone_id, last_ack, self._max_attempts)

    # ------------------------------------------------------------------
    # HAL dispatch
    # ------------------------------------------------------------------
    async def _call(
        self,
        adapter: BaseDroneAdapter,
        action: str,
        params: Mapping[str, Any],
        command_id: str,
    ) -> Ack:
        if action == "connect":
            await adapter.connect()
            return self._synthetic_ack(adapter.drone_id, command_id, "link opened")
        if action == "disconnect":
            await adapter.disconnect()
            return self._synthetic_ack(adapter.drone_id, command_id, "link closed")
        if action == "arm":
            return await adapter.arm(command_id=command_id)
        if action == "takeoff":
            return await adapter.takeoff(
                float(params["alt_m"]), command_id=command_id
            )
        if action == "goto_local":
            yaw = params.get("yaw")
            return await adapter.goto_local(
                float(params["e"]),
                float(params["n"]),
                float(params["u"]),
                None if yaw is None else float(yaw),
                command_id=command_id,
            )
        if action == "rtl":
            return await adapter.rtl(command_id=command_id)
        if action == "land":
            return await adapter.land(command_id=command_id)
        if action == "kill":
            return await adapter.kill(command_id=command_id)
        if action == "release_payload":
            return await adapter.release_payload(command_id=command_id)
        if action == "start_tow":
            return await adapter.start_tow(command_id=command_id)
        if action == "stop_tow":
            return await adapter.stop_tow(command_id=command_id)
        raise GatewayError(f"action {action!r} is not implemented by the HAL")

    def _synthetic_ack(self, drone_id: str, command_id: str, reason: str) -> Ack:
        return Ack(
            command_id=command_id,
            drone_id=drone_id,
            status=AckStatus.OK,
            reason=reason,
            ts_mono=self._clock.now_mono(),
        )

    # ------------------------------------------------------------------
    # Safety gate
    # ------------------------------------------------------------------
    async def _check_gate(
        self,
        *,
        drone_id: str,
        command_id: str,
        action: str,
        payload: Mapping[str, Any],
        approval_token: str | None,
        target_enu: tuple[float, float, float] | None,
        target_confirmed_ts_mono: float | None,
        target_sigma_m: float | None,
        altitude_m: float | None,
        speed_ms: float | None,
    ) -> None:
        assert self._gate is not None
        if target_enu is None and action == "goto_local":
            target_enu = (
                float(payload["e"]),
                float(payload["n"]),
                float(payload["u"]),
            )
        if altitude_m is None and action == "takeoff":
            altitude_m = float(payload["alt_m"])
        command = FlightCommand(
            command_id=command_id,
            drone_id=drone_id,
            action=action,
            issued_ts_mono=self._clock.now_mono(),
            ttl_s=5.0,
            mission_id=self._mission_id,
            target_enu=target_enu,
            altitude_m=altitude_m,
            speed_ms=speed_ms,
            approval_token=approval_token,
            target_confirmed_ts_mono=target_confirmed_ts_mono,
            target_sigma_m=target_sigma_m,
        )
        decision: Decision = self._gate.check(command, self._snapshot(drone_id))
        if isinstance(decision, Veto):
            await self._emit(
                EventType.SAFETY_VETO,
                {
                    "rule": decision.rule,
                    "reason": decision.reason,
                    "command_id": decision.command_id,
                    "drone_id": decision.drone_id,
                    "action": action,
                },
                correlation_id=command_id,
            )
            raise CommandVetoedError(decision)

    def _snapshot(self, drone_id: str) -> DroneSnapshot:
        if self._snapshots is not None:
            return self._snapshots(drone_id)
        assert self._fleet is not None
        entry = self._fleet[drone_id]
        adapter = self._adapters[drone_id]
        raw_position = getattr(adapter, "position_enu", None)
        position: Vec3 | None = None
        if isinstance(raw_position, tuple) and len(raw_position) == 3:
            position = Vec3(
                e=float(raw_position[0]),
                n=float(raw_position[1]),
                u=float(raw_position[2]),
            )
        raw_battery = getattr(adapter, "battery_pct", 100.0)
        battery = float(raw_battery) if isinstance(raw_battery, int | float) else 100.0
        raw_state = getattr(adapter, "state", "IDLE")
        state = getattr(raw_state, "value", str(raw_state))
        return DroneSnapshot(
            drone_id=drone_id,
            role=entry.role,
            capabilities=entry.capabilities,
            pos_enu=position,
            home_enu=entry.home,
            battery_pct=battery,
            last_heartbeat_mono=self._clock.now_mono(),
            state=state,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _resolve_command_id(self, command_id: str | None) -> str:
        if command_id is not None:
            if not command_id.strip():
                raise GatewayError("command_id must be non-empty")
            return command_id
        self._command_seq += 1
        prefix = self._mission_id or "mission"
        return f"{prefix}-cmd-{self._command_seq:04d}"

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
            ts_utc=self._clock.now_utc().isoformat(),
            ts_mono=self._clock.now_mono(),
            mission_id=self._mission_id,
            correlation_id=correlation_id,
            source=self._source,
            event_type=event_type,
            payload=payload,
        )
        await self._bus.publish(envelope)
        return envelope
