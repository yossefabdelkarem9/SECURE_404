"""Mission orchestration for the first working vertical slice (Task 1.4).

``MissionRunner`` executes a **validated** :class:`MissionPlan` on one drone
through the HAL, and records every step of the run on the event bus.  It is
deliberately narrower than §7.15:

- one mission at a time, one assigned drone;
- the plan is supplied by the caller (``PlanCompiler``/``PlanValidator``
  arrive in later tasks);
- only ``TAKEOFF``, ``GOTO``, ``RETURN_TO_LAUNCH`` and ``LAND`` steps are
  executable — anything else fails loudly instead of guessing.

Event sourcing
--------------
The runner subscribes ``*`` on the bus and appends every delivered envelope
to :class:`~aegis.core.event_store.EventStore`.  Its own events therefore
travel the same path as telemetry and state changes: publish → queue →
persist.  :meth:`MissionRunner._flush` waits on the subscription queue so
that ``run()`` never returns before the database matches the bus, which is
what makes the integration test deterministic.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from aegis.adapters.base_adapter import BaseDroneAdapter
from aegis.contracts import (
    Ack,
    AckStatus,
    ActionType,
    Envelope,
    EventType,
    MissionPlan,
    PlanStep,
)
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus, Subscription
from aegis.core.event_store import EventStore
from aegis.core.ids import Uuid7Factory

__all__ = ["MissionRunError", "MissionRunResult", "MissionRunner"]

CommandCall = Callable[[str], Awaitable[Ack]]
"""Callable that executes one HAL command for a given ``command_id``."""


class MissionRunError(RuntimeError):
    """Raised when a mission cannot be executed to completion."""


@dataclass(frozen=True)
class MissionRunResult:
    """Outcome of one :meth:`MissionRunner.run` call."""

    mission_id: str
    state: str
    steps_executed: int
    commands: tuple[Ack, ...]


class MissionRunner:
    """Execute a fixed plan on one drone and persist the whole event stream."""

    def __init__(
        self,
        *,
        bus: EventBus,
        store: EventStore,
        clock: Clock,
        adapters: Mapping[str, BaseDroneAdapter],
        source: str = "MISSION_RUNNER",
    ) -> None:
        if not adapters:
            raise ValueError("MissionRunner needs at least one adapter")
        self._bus = bus
        self._store = store
        self._clock = clock
        self._adapters = dict(adapters)
        self._source = source
        self._ids = Uuid7Factory(clock, tag=source)

        self._subscription: Subscription | None = None
        self._mission_id: str | None = None
        self._seq = 0
        self._command_seq = 0

    # ------------------------------------------------------------------
    # Wiring
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Connect the store and start persisting every bus event."""
        if self._subscription is not None:
            return
        await self._store.connect()
        self._subscription = self._bus.subscribe(
            "*",
            self._persist,
            qsize=10_000,
            lossy=False,
        )

    async def close(self) -> None:
        """Flush pending events and stop persisting."""
        if self._subscription is None:
            return
        await self._flush()
        subscription, self._subscription = self._subscription, None
        await subscription.close()

    async def _persist(self, envelope: Envelope) -> None:
        await self._store.append(envelope)

    async def _flush(self) -> None:
        """Wait until every enqueued event has been handed to the store."""
        if self._subscription is not None:
            await self._subscription.queue.join()

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------
    async def run(self, plan: MissionPlan, *, drone_id: str) -> MissionRunResult:
        """Execute ``plan`` on ``drone_id`` and return the command acks."""
        try:
            adapter = self._adapters[drone_id]
        except KeyError as exc:
            raise MissionRunError(f"unknown drone {drone_id!r}") from exc

        await self.start()
        self._mission_id = plan.mission_id
        adapter.mission_id = plan.mission_id

        created_ts_utc = self._clock.now_utc().isoformat()
        plan_json = plan.model_dump_json()
        acks: list[Ack] = []
        executed = 0

        await self._emit(
            EventType.MISSION_STATE_CHANGED,
            {
                "mission_id": plan.mission_id,
                "state": "RUNNING",
                "planned_steps": len(plan.steps),
            },
        )
        await self._store.upsert_mission(
            plan.mission_id,
            "RUNNING",
            created_ts_utc=created_ts_utc,
            plan_json=plan_json,
        )

        try:
            acks.append(await self._connect(adapter, drone_id))
            acks.append(
                await self._command(
                    drone_id,
                    "arm",
                    {},
                    lambda cid: adapter.arm(command_id=cid),
                )
            )

            for step in plan.steps:
                acks.append(await self._dispatch(adapter, drone_id, plan, step))
                executed += 1

            await adapter.disconnect()
            await self._emit(
                EventType.MISSION_STATE_CHANGED,
                {
                    "mission_id": plan.mission_id,
                    "state": "COMPLETED",
                    "executed_steps": executed,
                },
            )
            await self._store.upsert_mission(
                plan.mission_id,
                "COMPLETED",
                created_ts_utc=created_ts_utc,
                plan_json=plan_json,
            )
        except Exception as exc:
            await self._emit(
                EventType.MISSION_STATE_CHANGED,
                {
                    "mission_id": plan.mission_id,
                    "state": "FAILED",
                    "reason": str(exc),
                },
            )
            await self._store.upsert_mission(
                plan.mission_id,
                "FAILED",
                created_ts_utc=created_ts_utc,
                plan_json=plan_json,
            )
            raise
        finally:
            await adapter.disconnect()
            await self._flush()

        return MissionRunResult(
            mission_id=plan.mission_id,
            state="COMPLETED",
            steps_executed=executed,
            commands=tuple(acks),
        )

    async def _connect(self, adapter: BaseDroneAdapter, drone_id: str) -> Ack:
        """Open the link; the HAL returns ``None`` here, so the runner acks."""
        command_id = self._next_command_id()
        await self._emit(
            EventType.COMMAND_SENT,
            {
                "command_id": command_id,
                "drone_id": drone_id,
                "action": "connect",
                "params": {},
            },
            correlation_id=command_id,
        )
        try:
            await adapter.connect()
        except Exception as exc:
            ack = Ack(
                command_id=command_id,
                drone_id=drone_id,
                status=AckStatus.REJECTED,
                reason=str(exc),
                ts_mono=self._clock.now_mono(),
            )
            await self._record_ack(ack, "connect")
            raise MissionRunError(f"connect failed on {drone_id}: {exc}") from exc

        ack = Ack(
            command_id=command_id,
            drone_id=drone_id,
            status=AckStatus.OK,
            ts_mono=self._clock.now_mono(),
        )
        await self._record_ack(ack, "connect")
        return ack

    async def _dispatch(
        self,
        adapter: BaseDroneAdapter,
        drone_id: str,
        plan: MissionPlan,
        step: PlanStep,
    ) -> Ack:
        """Translate one plan step into a HAL command."""
        match step.action:
            case ActionType.TAKEOFF:
                altitude = float(step.params.get("alt_m", plan.coverage.altitude_m))
                return await self._command(
                    drone_id,
                    "takeoff",
                    {"alt_m": altitude},
                    lambda cid: adapter.takeoff(altitude, command_id=cid),
                )
            case ActionType.GOTO:
                east = float(step.params["e"])
                north = float(step.params["n"])
                up = float(step.params["u"])
                raw_yaw = step.params.get("yaw")
                yaw = None if raw_yaw is None else float(raw_yaw)
                return await self._command(
                    drone_id,
                    "goto_local",
                    {"e": east, "n": north, "u": up, "yaw": yaw},
                    lambda cid: adapter.goto_local(east, north, up, yaw, command_id=cid),
                )
            case ActionType.RETURN_TO_LAUNCH:
                return await self._command(
                    drone_id,
                    "rtl",
                    {},
                    lambda cid: adapter.rtl(command_id=cid),
                )
            case ActionType.LAND:
                return await self._command(
                    drone_id,
                    "land",
                    {},
                    lambda cid: adapter.land(command_id=cid),
                )
            case _:
                raise MissionRunError(
                    f"action {step.action.value} is outside the Task 1.4 walking skeleton"
                )

    async def _command(
        self,
        drone_id: str,
        action: str,
        params: dict[str, Any],
        call: CommandCall,
    ) -> Ack:
        """Send one command, log ``COMMAND_SENT``/``COMMAND_ACKED``, check it."""
        command_id = self._next_command_id()
        await self._emit(
            EventType.COMMAND_SENT,
            {
                "command_id": command_id,
                "drone_id": drone_id,
                "action": action,
                "params": params,
            },
            correlation_id=command_id,
        )

        ack = await call(command_id)
        await self._record_ack(ack, action)

        if ack.status is not AckStatus.OK:
            raise MissionRunError(
                f"command {action!r} on {drone_id} failed: "
                f"{ack.status} ({ack.reason or 'no reason'})"
            )
        return ack

    async def _record_ack(self, ack: Ack, action: str) -> None:
        await self._emit(
            EventType.COMMAND_ACKED,
            {
                "command_id": ack.command_id,
                "drone_id": ack.drone_id,
                "action": action,
                "status": str(ack.status),
                "reason": ack.reason,
            },
            correlation_id=ack.command_id,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _next_command_id(self) -> str:
        self._command_seq += 1
        mission = self._mission_id or "mission"
        return f"{mission}-cmd-{self._command_seq:03d}"

    async def _emit(
        self,
        event_type: EventType,
        payload: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> Envelope:
        self._seq += 1
        envelope = Envelope(
            event_id=self._ids.new(),
            seq=self._seq,
            ts_utc=self._clock.now_utc().isoformat(),
            ts_mono=self._clock.now_mono(),
            mission_id=self._mission_id,
            correlation_id=correlation_id,
            source=self._source,
            type=event_type,
            payload=payload,
        )
        await self._bus.publish(envelope)
        return envelope
