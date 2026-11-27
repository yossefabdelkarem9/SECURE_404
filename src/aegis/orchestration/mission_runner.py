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

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from shapely.geometry import Polygon as ShapelyPolygon

from aegis.adapters.base_adapter import BaseDroneAdapter
from aegis.cognitive.plan_compiler import PlanningSettings, load_planning_settings
from aegis.contracts import (
    Ack,
    AckStatus,
    ActionType,
    DroneRole,
    Envelope,
    EventType,
    MissionPlan,
    PlanStep,
)
from aegis.core.clock import Clock
from aegis.core.event_bus import EventBus, Subscription
from aegis.core.event_store import EventStore
from aegis.core.fleet_registry import Fleet
from aegis.core.ids import Uuid7Factory
from aegis.core.state_machine import MissionFSM
from aegis.planning.coverage import CoverageConfig, ScoutState, plan_coverage

from .fleet_gateway import (
    CommandFailedError,
    CommandOutcome,
    CommandTimeoutError,
    FleetGateway,
    GatewayError,
)

__all__ = [
    "MissionRunError",
    "MissionRunResult",
    "MissionRunner",
    "ScoutAssignment",
    "ScoutController",
    "ScoutRunResult",
    "SwarmMissionRunner",
    "SwarmRunResult",
    "SwarmSession",
]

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


# ======================================================================
# Task 4.3 — multi-scout execution with pausable sector progress
# ======================================================================
@dataclass(frozen=True, slots=True)
class ScoutAssignment:
    """One scout, its coverage chunk and the altitude it will fly."""

    drone_id: str
    chunk_index: int
    waypoints: tuple[tuple[float, float, float], ...]
    altitude_m: float
    length_m: float
    energy_margin: float


class ScoutController:
    """Pause/resume handle for one scout's sector.

    The incident manager calls :meth:`pin` when a target is confirmed.  The
    scout finishes its current waypoint, flies to the target and hovers until
    :meth:`resume`; the waypoint index is **not** advanced, so the remaining
    sector is flown exactly once after the rescue hands off.
    """

    def __init__(
        self,
        drone_id: str,
        waypoints: Sequence[tuple[float, float, float]],
        *,
        altitude_m: float,
    ) -> None:
        if not drone_id:
            raise ValueError("drone_id must be non-empty")
        if altitude_m <= 0.0:
            raise ValueError("altitude_m must be positive")
        self.drone_id = drone_id
        self.altitude_m = altitude_m
        self._waypoints: list[tuple[float, float, float]] = list(waypoints)
        self._index = 0
        self._version = 0
        self._changed = asyncio.Event()
        self._changed.set()
        self._pinned = False
        self._hold_enu: tuple[float, float] | None = None
        self._finish = False
        self._failed = False
        self._done = False
        self._scan_complete = False
        self._paused_count = 0
        self._state = "READY"

    # -- state ----------------------------------------------------------
    @property
    def state(self) -> str:
        """Current scout state for progress events."""
        return self._state

    @property
    def pinned(self) -> bool:
        """Whether the scout is holding for an incident."""
        return self._pinned

    def is_pinned(self) -> bool:
        """Method form of :attr:`pinned` for loops mypy would over-narrow."""
        return self._pinned

    @property
    def hold_enu(self) -> tuple[float, float] | None:
        """Current hover point while pinned."""
        return self._hold_enu

    @property
    def failed(self) -> bool:
        """Whether a command failure stopped this scout."""
        return self._failed

    @property
    def done(self) -> bool:
        """Whether the flight task has finished (RTL/land or failure)."""
        return self._done

    @property
    def finish_requested(self) -> bool:
        """Whether the session asked this scout to return home."""
        return self._finish

    @property
    def scan_complete(self) -> bool:
        """Whether every currently assigned waypoint has been flown."""
        return self._scan_complete

    @property
    def progress_index(self) -> int:
        """Index of the next waypoint to fly."""
        return self._index

    @property
    def total_waypoints(self) -> int:
        """Current number of waypoints (grows on reassignment)."""
        return len(self._waypoints)

    @property
    def remaining_count(self) -> int:
        """Waypoints still to fly."""
        return max(0, len(self._waypoints) - self._index)

    @property
    def paused_count(self) -> int:
        """How many times the scout was pinned for an incident."""
        return self._paused_count

    @property
    def version(self) -> int:
        """Monotonic change counter used to wait without races."""
        return self._version

    # -- work list ------------------------------------------------------
    def next_waypoint(self) -> tuple[float, float, float] | None:
        """Return the current waypoint, or ``None`` when the chunk is done."""
        if self._index >= len(self._waypoints):
            return None
        return self._waypoints[self._index]

    def advance(self) -> None:
        """Mark the current waypoint as flown."""
        if self._index < len(self._waypoints):
            self._index += 1

    def remaining_waypoints(self) -> tuple[tuple[float, float, float], ...]:
        """Every waypoint that has not been flown yet."""
        return tuple(self._waypoints[self._index :])

    def drop_remaining(self) -> None:
        """Remove the remaining waypoints (they were reassigned or lost)."""
        self._index = len(self._waypoints)

    def append_waypoints(self, waypoints: Sequence[tuple[float, float, float]]) -> None:
        """Add work (used for failure reassignment)."""
        if not waypoints:
            return
        self._waypoints.extend(waypoints)
        self._scan_complete = False
        self._state = "REASSIGNED"
        self._notify()

    def request_finish(self) -> None:
        """Ask the scout to RTL after its current waypoint."""
        self._finish = True
        self._notify()

    def mark_scanning(self) -> None:
        """Record that the scout is flying its sector."""
        if not self._failed and not self._done:
            self._state = "SCANNING"

    def mark_scan_complete(self) -> None:
        """Record that every assigned waypoint is done."""
        self._scan_complete = True
        self._state = "SCAN_COMPLETE"
        self._notify()

    def mark_failed(self) -> None:
        """Record a command failure."""
        self._failed = True
        self._state = "FAILED"
        self._notify()

    def mark_done(self, state: str = "DONE") -> None:
        """Record that the flight task has exited."""
        self._done = True
        self._state = state
        self._notify()

    # -- pin / resume ---------------------------------------------------
    async def pin(self, hold_enu: tuple[float, float] | None = None) -> None:
        """Hold the scout (optionally flying to ``hold_enu`` first)."""
        if not self._pinned:
            self._paused_count += 1
        self._pinned = True
        self._hold_enu = hold_enu
        self._state = "HOVER_AND_TRACK"
        self._notify()

    async def update_hold(self, hold_enu: tuple[float, float]) -> None:
        """Move the hover point as the victim drifts."""
        if not self._pinned:
            return
        self._hold_enu = hold_enu
        self._notify()

    async def resume(self) -> None:
        """Release the scout; it continues from the unflown waypoint."""
        self._pinned = False
        self._hold_enu = None
        if not self._failed and not self._done:
            self._state = "SCANNING"
        self._notify()

    async def wait_for_change(self, seen_version: int | None = None) -> int:
        """Wait until the controller changes, without losing a wake-up."""
        seen = self._version if seen_version is None else seen_version
        while self._version == seen:
            self._changed.clear()
            if self._version != seen:
                break
            await self._changed.wait()
        return self._version

    def _notify(self) -> None:
        self._version += 1
        self._changed.set()


@dataclass(frozen=True, slots=True)
class ScoutRunResult:
    """What one scout did during the mission."""

    drone_id: str
    chunk_index: int
    waypoints_total: int
    waypoints_flown: int
    paused_count: int
    state: str


@dataclass(frozen=True, slots=True)
class SwarmRunResult:
    """Outcome of one :meth:`SwarmSession.execute` call."""

    mission_id: str
    state: str
    coverage_complete: bool
    scouts: tuple[ScoutRunResult, ...]
    reassignments: tuple[tuple[str, str, int], ...]
    commands: tuple[CommandOutcome, ...]


class SwarmSession:
    """Prepared multi-scout mission; call :meth:`execute` to fly it."""

    def __init__(
        self,
        *,
        runner: SwarmMissionRunner,
        plan: MissionPlan,
        assignments: tuple[ScoutAssignment, ...],
        controllers: Mapping[str, ScoutController],
    ) -> None:
        self.runner = runner
        self.plan = plan
        self.assignments = assignments
        self.controllers = dict(controllers)
        self.fsm = MissionFSM(plan.mission_id)
        self.reassignments: list[tuple[str, str, int]] = []
        self.commands: list[CommandOutcome] = []
        self.coverage_complete = True
        self._unassigned_waypoints = 0
        self._tasks: list[asyncio.Task[None]] = []
        self._executed = False
        self._finished = False
        self._fsm_subscription: Subscription | None = None

    # -- lifecycle ------------------------------------------------------
    def attach_fsm(self, subscription: Subscription) -> None:
        """Attach the live FSM subscription created by the runner."""
        self._fsm_subscription = subscription

    async def execute(self) -> SwarmRunResult:
        """Fly every scout chunk in parallel and return the outcome."""
        if self._executed:
            raise MissionRunError("this session has already been executed")
        self._executed = True
        runner = self.runner
        await runner._emit_state(
            "RUNNING",
            planned_steps=len(self.plan.steps),
            scouts=len(self.assignments),
        )
        await runner._persist_mission("RUNNING")
        self._tasks = [
            asyncio.create_task(self._run_scout(controller), name=f"aegis-scout-{drone_id}")
            for drone_id, controller in self.controllers.items()
        ]
        results = await asyncio.gather(*self._tasks, return_exceptions=True)
        errors = [result for result in results if isinstance(result, BaseException)]
        state = "FAILED" if errors else "COMPLETED"
        self.coverage_complete = self._unassigned_waypoints == 0 and not errors
        await runner._emit_state(
            state,
            scouts=len(self.assignments),
            coverage_complete=self.coverage_complete,
            reassignments=len(self.reassignments),
        )
        await runner._persist_mission(state)
        if self._fsm_subscription is not None:
            await self._fsm_subscription.queue.join()
            subscription, self._fsm_subscription = self._fsm_subscription, None
            await subscription.close()
        await runner._flush()
        scouts = tuple(
            ScoutRunResult(
                drone_id=controller.drone_id,
                chunk_index=self._chunk_index(controller.drone_id),
                waypoints_total=controller.total_waypoints,
                waypoints_flown=controller.progress_index,
                paused_count=controller.paused_count,
                state=controller.state,
            )
            for controller in self.controllers.values()
        )
        return SwarmRunResult(
            mission_id=self.plan.mission_id,
            state=state,
            coverage_complete=self.coverage_complete,
            scouts=scouts,
            reassignments=tuple(self.reassignments),
            commands=tuple(self.commands),
        )

    async def finish(self) -> None:
        """Ask every scout to RTL/land after the current waypoint."""
        if self._finished:
            return
        self._finished = True
        for controller in self.controllers.values():
            controller.request_finish()

    async def wait_for_coverage(self, *, timeout_s: float = 3600.0) -> None:
        """Block until every chunk is flown, failed or waiting for finish."""
        clock = self.runner.clock
        deadline = clock.now_mono() + timeout_s
        while clock.now_mono() <= deadline:
            if all(
                controller.failed or controller.done or controller.scan_complete
                for controller in self.controllers.values()
            ):
                return
            await clock.sleep(0.5)
        raise MissionRunError("timed out waiting for coverage to finish")

    def _chunk_index(self, drone_id: str) -> int:
        for assignment in self.assignments:
            if assignment.drone_id == drone_id:
                return assignment.chunk_index
        return -1

    # -- scout task -----------------------------------------------------
    async def _run_scout(self, controller: ScoutController) -> None:
        drone_id = controller.drone_id
        try:
            await self._command(drone_id, "connect")
            await self._command(drone_id, "arm")
            await self._command(
                drone_id, "takeoff", {"alt_m": controller.altitude_m}
            )
            controller.mark_scanning()
            await self._coverage_event(controller, state="SCANNING")
            while not controller.finish_requested:
                await self._track_if_pinned(controller)
                version = controller.version
                waypoint = controller.next_waypoint()
                if waypoint is None:
                    controller.mark_scan_complete()
                    await self._coverage_event(controller, state="SCAN_COMPLETE")
                    await controller.wait_for_change(version)
                    continue
                controller.mark_scanning()
                await self._command(
                    drone_id,
                    "goto_local",
                    {"e": waypoint[0], "n": waypoint[1], "u": waypoint[2]},
                )
                controller.advance()
                if controller.remaining_count == 0:
                    controller.mark_scan_complete()
                await self._coverage_event(
                    controller,
                    state="SCANNING" if controller.remaining_count else "SCAN_COMPLETE",
                )
            await self._command(drone_id, "rtl")
            await self._command(drone_id, "land")
            controller.mark_done("COMPLETED")
        except (CommandTimeoutError, CommandFailedError) as exc:
            controller.mark_failed()
            remaining = controller.remaining_waypoints()
            controller.drop_remaining()
            await self._coverage_event(
                controller, state="FAILED", reason=str(exc)
            )
            await self._reassign(controller, remaining)
            with contextlib.suppress(GatewayError):
                await self._command(drone_id, "rtl")
            controller.mark_done("FAILED")

    async def _track_if_pinned(self, controller: ScoutController) -> None:
        if not controller.pinned:
            return
        await self._coverage_event(controller, state="PAUSED")
        last: tuple[float, float] | None = None
        while controller.is_pinned():
            version = controller.version
            target = controller.hold_enu
            if target is not None and target != last:
                await self._command(
                    controller.drone_id,
                    "goto_local",
                    {
                        "e": target[0],
                        "n": target[1],
                        "u": controller.altitude_m,
                    },
                )
                last = target
            await controller.wait_for_change(version)
        await self._coverage_event(controller, state="RESUMED")

    async def _reassign(
        self,
        failed: ScoutController,
        remaining: tuple[tuple[float, float, float], ...],
    ) -> None:
        if not remaining:
            return
        candidates = [
            controller
            for controller in self.controllers.values()
            if controller is not failed
            and not controller.failed
            and not controller.done
            and not controller.finish_requested
        ]
        if not candidates:
            self._unassigned_waypoints += len(remaining)
            self.coverage_complete = False
            await self.runner._emit(
                EventType.COVERAGE_PROGRESS,
                {
                    "mission_id": self.plan.mission_id,
                    "drone_id": failed.drone_id,
                    "state": "UNASSIGNED",
                    "waypoints": len(remaining),
                },
            )
            return
        target = min(candidates, key=lambda item: (item.remaining_count, item.drone_id))
        target.append_waypoints(remaining)
        self.reassignments.append((failed.drone_id, target.drone_id, len(remaining)))
        await self._coverage_event(
            target,
            state="REASSIGNED",
            extra={
                "reassigned_from": failed.drone_id,
                "waypoints": len(remaining),
            },
        )

    async def _coverage_event(
        self,
        controller: ScoutController,
        *,
        state: str,
        reason: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "mission_id": self.plan.mission_id,
            "drone_id": controller.drone_id,
            "state": state,
            "waypoint_index": controller.progress_index,
            "waypoints_total": controller.total_waypoints,
            "percent": round(
                100.0
                * controller.progress_index
                / max(1, controller.total_waypoints),
                2,
            ),
        }
        if reason is not None:
            payload["reason"] = reason
        if extra is not None:
            payload.update(extra)
        await self.runner._emit(EventType.COVERAGE_PROGRESS, payload)

    async def _command(
        self,
        drone_id: str,
        action: str,
        params: Mapping[str, Any] | None = None,
    ) -> CommandOutcome:
        outcome = await self.runner.gateway.execute(drone_id, action, params)
        self.commands.append(outcome)
        return outcome


class SwarmMissionRunner:
    """Plan → parallel scout chunks through one safety-gated gateway."""

    def __init__(
        self,
        *,
        bus: EventBus,
        store: EventStore,
        clock: Clock,
        gateway: FleetGateway,
        fleet: Fleet,
        settings: PlanningSettings | None = None,
        source: str = "SWARM_RUNNER",
    ) -> None:
        if len(fleet) == 0:
            raise ValueError("SwarmMissionRunner needs a non-empty fleet")
        self._bus = bus
        self._store = store
        self._clock = clock
        self._gateway = gateway
        self._fleet = fleet
        self._settings = load_planning_settings() if settings is None else settings
        self._source = source
        self._ids = Uuid7Factory(clock, tag=source)
        self._subscription: Subscription | None = None
        self._mission_id: str | None = None
        self._plan: MissionPlan | None = None
        self._created_ts_utc: str | None = None
        self._seq = 0

    # -- introspection --------------------------------------------------
    @property
    def clock(self) -> Clock:
        """Injected clock (sessions use it for virtual waiting)."""
        return self._clock

    @property
    def gateway(self) -> FleetGateway:
        """The command channel every scout and rescue uses."""
        return self._gateway

    @property
    def fleet(self) -> Fleet:
        """The fleet registry used for coverage assignment."""
        return self._fleet

    # -- persistence ----------------------------------------------------
    async def start(self) -> None:
        """Start persisting every bus event."""
        if self._subscription is not None:
            return
        await self._store.connect()
        self._subscription = self._bus.subscribe(
            "*", self._persist, qsize=100_000, lossy=False
        )

    async def close(self) -> None:
        """Flush and stop persisting."""
        if self._subscription is None:
            return
        await self._flush()
        subscription, self._subscription = self._subscription, None
        await subscription.close()

    async def _persist(self, envelope: Envelope) -> None:
        await self._store.append(envelope)

    async def _flush(self) -> None:
        if self._subscription is not None:
            await self._subscription.queue.join()

    async def _persist_mission(self, state: str) -> None:
        assert self._mission_id is not None
        assert self._plan is not None
        assert self._created_ts_utc is not None
        await self._store.upsert_mission(
            self._mission_id,
            state,
            created_ts_utc=self._created_ts_utc,
            plan_json=self._plan.model_dump_json(),
        )

    # -- preparation ----------------------------------------------------
    async def prepare(
        self,
        plan: MissionPlan,
        *,
        drone_ids: Sequence[str] | None = None,
    ) -> SwarmSession:
        """Compute coverage, split it into chunks and build the controllers."""
        await self.start()
        if plan.mission_type.value in {"STATUS_QUERY", "ABORT"}:
            raise MissionRunError(f"{plan.mission_type} has no coverage to fly")
        self._mission_id = plan.mission_id
        self._plan = plan
        self._created_ts_utc = self._clock.now_utc().isoformat()

        entries = [
            entry
            for entry in self._fleet.find(role=DroneRole.ROLE_SCOUT)
            if self._gateway.has_drone(entry.drone_id)
        ]
        if drone_ids is not None:
            wanted = set(drone_ids)
            entries = [entry for entry in entries if entry.drone_id in wanted]
        if not entries:
            raise MissionRunError("no scout adapter is available for this mission")

        camera = next(
            (
                entry.capabilities.camera
                for entry in entries
                if entry.capabilities.camera is not None
            ),
            None,
        )
        if camera is None:
            raise MissionRunError("no available scout declares a camera")

        states: list[ScoutState] = []
        for entry in entries:
            energy = entry.capabilities.energy
            if energy is None:
                continue
            states.append(
                ScoutState(
                    drone_id=entry.drone_id,
                    home_enu=(entry.home[0], entry.home[1]),
                    battery_pct=100.0,
                    energy=energy,
                    max_speed_ms=entry.capabilities.max_speed_ms,
                )
            )
        if not states:
            raise MissionRunError("no available scout declares an energy model")

        config = CoverageConfig(
            camera=camera,
            altitude_m=plan.coverage.altitude_m,
            overlap=plan.coverage.overlap,
            speed_ms=plan.coverage.speed_ms,
            min_scouts=min(plan.coverage.min_scouts, len(states)),
            max_scouts=min(plan.coverage.max_scouts, len(states)),
            margin=0.10,
            reserve_pct=20.0,
            hold_s=self._settings.hold_s,
            energy_safety_factor=1.2,
            sweep_step_deg=15.0,
        )
        coverage = plan_coverage(
            ShapelyPolygon(plan.area.polygon_enu), states, config
        )
        if not coverage.feasible:
            raise MissionRunError(
                f"coverage infeasible: {coverage.reason or 'unknown reason'}"
            )

        assignments: list[ScoutAssignment] = []
        controllers: dict[str, ScoutController] = {}
        for assignment in coverage.assignments:
            waypoints = tuple(
                (float(east), float(north), float(assignment.transit_altitude_m))
                for east, north in assignment.chunk.points
            )
            if not waypoints:
                continue
            assignments.append(
                ScoutAssignment(
                    drone_id=assignment.drone_id,
                    chunk_index=assignment.chunk_index,
                    waypoints=waypoints,
                    altitude_m=assignment.transit_altitude_m,
                    length_m=assignment.chunk.length_m,
                    energy_margin=assignment.margin,
                )
            )
            controllers[assignment.drone_id] = ScoutController(
                assignment.drone_id,
                waypoints,
                altitude_m=assignment.transit_altitude_m,
            )
        if not controllers:
            raise MissionRunError("coverage produced no flyable waypoints")

        session = SwarmSession(
            runner=self,
            plan=plan,
            assignments=tuple(assignments),
            controllers=controllers,
        )
        session.attach_fsm(
            self._bus.subscribe("*", session.fsm.handle, qsize=100_000, lossy=False)
        )
        return session

    async def run(
        self,
        plan: MissionPlan,
        *,
        drone_ids: Sequence[str] | None = None,
    ) -> SwarmRunResult:
        """Prepare and immediately execute a mission (no incident manager)."""
        session = await self.prepare(plan, drone_ids=drone_ids)
        await session.finish()
        return await session.execute()

    # -- events ---------------------------------------------------------
    async def _emit_state(self, state: str, **payload: Any) -> Envelope:
        body: dict[str, Any] = {
            "mission_id": self._mission_id,
            "state": state,
            **payload,
        }
        return await self._emit(EventType.MISSION_STATE_CHANGED, body)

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
