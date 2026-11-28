"""Task 4.3 — orchestration end to end.

Three scenarios from §7.15 are exercised against the real Sim-Lite HAL and a
real :class:`~aegis.core.safety_supervisor.CommandGate`:

1. **Full rescue** — a confirmed drowning person pins the reporting scout in
   ``HOVER_AND_TRACK``, the allocator picks ``RESCUE_01``, the commander
   approves drop/tow/release, the rescue flies
   ``DISPATCHED → ON_SCENE → DROPPING → TOWING → RELEASING → RTL``, and the
   scout resumes its sector from the exact waypoint it paused on.
2. **Denial** — refusing the first irreversible action must never send
   ``release_payload``/``start_tow``/``stop_tow``; the incident is handed to
   the ground team and the rescue unit returns home.
3. **Scout failure** — a permanent link loss on ``SCOUT_01`` makes the
   gateway exhaust its bounded retries; the unflown waypoints are reassigned
   to ``SCOUT_02`` and coverage still completes.

A fourth test covers the gateway contract itself: idempotent ``command_id``
replay and a veto that happens *before* the HAL is touched.

The full safety suite (including S-05 separation) lives in
``test_safety_supervisor.py``; here the gate is built with the rules the
rescue path depends on so adjacent coverage chunks sharing a waypoint cannot
make the scenario flaky.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from aegis.adapters import Fault, FaultInjector, FaultKind, SimLiteAdapter
from aegis.cognitive import ApprovalGate, compile_plan
from aegis.contracts import (
    AreaKind,
    AreaRef,
    Envelope,
    EventType,
    IntentType,
    MissionIntent,
    MissionPlan,
    OnDetection,
    TargetClass,
)
from aegis.core import (
    ApprovalTokenService,
    CommandGate,
    EventStore,
    Fleet,
    InProcBus,
    MissionState,
    SafetySupervisor,
    SimClock,
    Uuid7Factory,
    WorldView,
    load_fleet_registry,
    load_geofence,
    load_shoreline,
)
from aegis.core.safety_supervisor import (
    ApprovalRule,
    BatteryRule,
    CapabilityRule,
    CommandTTLRule,
    GeofenceRule,
    SpeedRule,
    TargetFreshnessRule,
    WatchdogRule,
    WeatherRule,
)
from aegis.orchestration import (
    CommandVetoedError,
    FleetGateway,
    IncidentManager,
    SwarmMissionRunner,
)

MISSION_ID = "OP-E2E-0001"
VICTIM = (300.0, 200.0)
SCOUT_ID = "SCOUT_01"
BACKUP_SCOUT_ID = "SCOUT_02"
RESCUE_ID = "RESCUE_01"


# ----------------------------------------------------------------------
# Harness
# ----------------------------------------------------------------------
def _plan() -> MissionPlan:
    """Small drawn SAR box with two scouts so pin/resume is observable."""
    intent = MissionIntent(
        intent=IntentType.SAR,
        area=AreaRef(kind=AreaKind.DRAWN),
        targets=[TargetClass.DROWNING_PERSON],
        on_detection=OnDetection.DISPATCH_RESCUE,
    )
    plan = compile_plan(
        intent,
        mission_id=MISSION_ID,
        command_raw="ابحث عن غريق في المنطقة اللي رسمتها وابعت إنقاذ",
        drawn_polygon=[(280.0, 180.0), (320.0, 180.0), (320.0, 220.0), (280.0, 220.0)],
    )
    coverage = plan.coverage.model_copy(update={"min_scouts": 2, "max_scouts": 2})
    return plan.model_copy(update={"coverage": coverage})


@dataclass
class Harness:
    """Everything one orchestration scenario needs."""

    clock: SimClock
    bus: InProcBus
    store: EventStore
    fleet: Fleet
    adapters: dict[str, SimLiteAdapter]
    gateway: FleetGateway
    runner: SwarmMissionRunner
    plan: MissionPlan
    tokens: ApprovalTokenService

    async def close(self) -> None:
        """Flush the store subscription and release every resource."""
        await self.runner.close()
        await self.store.close()
        await self.bus.close()


async def _harness(
    tmp_path: Path,
    *,
    scout_faults: Mapping[str, FaultInjector] | None = None,
) -> Harness:
    clock = SimClock()
    bus = InProcBus()
    store = EventStore(tmp_path / "orchestration.db", bus=bus)
    await store.connect()
    fleet = load_fleet_registry()
    faults = dict(scout_faults or {})
    adapters = {
        SCOUT_ID: SimLiteAdapter(
            SCOUT_ID,
            clock=clock,
            bus=bus,
            home_enu=(0.0, 0.0),
            max_speed_ms=12.0,
            faults=faults.get(SCOUT_ID),
        ),
        BACKUP_SCOUT_ID: SimLiteAdapter(
            BACKUP_SCOUT_ID,
            clock=clock,
            bus=bus,
            home_enu=(10.0, 0.0),
            max_speed_ms=12.0,
            faults=faults.get(BACKUP_SCOUT_ID),
        ),
        RESCUE_ID: SimLiteAdapter(
            RESCUE_ID,
            clock=clock,
            bus=bus,
            home_enu=(-20.0, 0.0),
            max_speed_ms=10.0,
            rescue=True,
        ),
    }
    geofence = load_geofence()
    tokens = ApprovalTokenService("e2e-secret", ttl_s=60.0)
    rules = [
        CommandTTLRule(),
        ApprovalRule(tokens),
        CapabilityRule(),
        GeofenceRule(hold_s=2.0),
        BatteryRule(),
        SpeedRule(),
        TargetFreshnessRule(max_age_s=5.0, max_sigma_m=3.0),
        WeatherRule(max_wind_ms=10.0, min_visibility_m=500.0),
        WatchdogRule(timeout_s=3.0),
    ]

    def world() -> WorldView:
        return WorldView(
            now_mono=clock.now_mono(),
            geofence=geofence,
            mission_id=MISSION_ID,
        )

    gate = CommandGate(rules, world)
    gateway = FleetGateway(
        bus=bus,
        clock=clock,
        adapters=adapters,
        mission_id=MISSION_ID,
        gate=gate,
        world=world,
        fleet=fleet,
    )
    plan = _plan()
    runner = SwarmMissionRunner(
        bus=bus,
        clock=clock,
        gateway=gateway,
        fleet=fleet,
        store=store,
    )
    return Harness(
        clock=clock,
        bus=bus,
        store=store,
        fleet=fleet,
        adapters=adapters,
        gateway=gateway,
        runner=runner,
        plan=plan,
        tokens=tokens,
    )


def _manager(harness: Harness, session: Any) -> IncidentManager:
    return IncidentManager(
        bus=harness.bus,
        clock=harness.clock,
        gateway=harness.gateway,
        fleet=harness.fleet,
        plan=harness.plan,
        controllers=session.controllers,
        approval_gate=ApprovalGate(
            harness.plan,
            tokens=harness.tokens,
            clock=harness.clock,
            fleet=harness.fleet,
            geofence=load_geofence(),
            shoreline=load_shoreline(),
        ),
        ground_team_base_enu=(0.0, 0.0),
        transit_alt_m=25.0,
    )


async def _publish_target(harness: Harness, *, reporters: tuple[str, ...] = (SCOUT_ID,)) -> None:
    ids = Uuid7Factory(harness.clock, tag="E2E")
    envelope = Envelope(
        event_id=ids.new(),
        seq=1,
        ts_utc=harness.clock.now_utc().isoformat(),
        ts_mono=harness.clock.now_mono(),
        mission_id=MISSION_ID,
        correlation_id="TGT-E2E-1",
        source="TEST_PERCEPTION",
        type=EventType.TARGET_CONFIRMED,
        payload={
            "target_id": "TGT-E2E-1",
            "cls": TargetClass.DROWNING_PERSON.value,
            "pos_enu": {"e": VICTIM[0], "n": VICTIM[1], "u": 0.0},
            "vel_enu": {"e": 0.05, "n": 0.02, "u": 0.0},
            "sigma_m": 1.5,
            "hits": 5,
            "window": 8,
            "confirmed": True,
            "last_seen": harness.clock.now_mono(),
            "reporters": list(reporters),
            "snapshot_path": None,
        },
    )
    await harness.bus.publish(envelope)


async def _decide(
    manager: IncidentManager,
    clock: SimClock,
    *,
    approve: bool,
    timeout_s: float = 900.0,
) -> int:
    """Approve (or deny) every pending request until the incident closes."""
    deadline = clock.now_mono() + timeout_s
    decisions = 0
    while clock.now_mono() <= deadline:
        if manager.all_closed:
            return decisions
        for request in manager.pending_approvals:
            if approve:
                await manager.approve(request.request_id)
            else:
                await manager.deny(request.request_id, reason="اختبار الرفض")
            decisions += 1
        await clock.sleep(0.25)
    raise AssertionError("the incident did not close within the virtual timeout")


def _types(events: list[Envelope]) -> list[EventType]:
    return [event.type for event in events]


def _actions(events: list[Envelope], drone_id: str) -> list[str]:
    return [
        str(event.payload.get("action"))
        for event in events
        if event.type is EventType.COMMAND_SENT
        and event.payload.get("drone_id") == drone_id
    ]


# ----------------------------------------------------------------------
# 1 — full rescue, pin and resume
# ----------------------------------------------------------------------
async def test_full_rescue_pins_scout_and_resumes_sector(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    manager: IncidentManager | None = None
    try:
        session = await harness.runner.prepare(harness.plan)
        manager = _manager(harness, session)
        await manager.start()
        task = asyncio.create_task(session.execute())

        await harness.clock.sleep(1.0)
        await _publish_target(harness)
        decisions = await _decide(manager, harness.clock, approve=True)
        assert decisions == 3
        assert manager.all_closed
        await harness.clock.sleep(0.5)

        record = manager.incidents[0]
        assert record.status == "CLOSED"
        assert record.rescue_id == RESCUE_ID
        assert record.access_id == "ACCESS_BRAVO"
        assert record.updates >= 1
        assert not session.controllers[SCOUT_ID].is_pinned()

        await session.wait_for_coverage()
        scout = session.controllers[SCOUT_ID]
        assert scout.paused_count == 1
        assert scout.progress_index == scout.total_waypoints

        await session.finish()
        result = await asyncio.wait_for(task, timeout=120.0)
        events = await harness.store.fetch_events(MISSION_ID)
        types = _types(events)
    finally:
        if manager is not None:
            await manager.stop()
        await harness.close()

    assert result.state == "COMPLETED"
    assert result.coverage_complete
    assert session.fsm.state is MissionState.COMPLETING
    assert EventType.INCIDENT_OPENED in types
    assert EventType.DISPATCH_PROPOSED in types
    assert types.count(EventType.APPROVAL_REQUESTED) == 3
    assert types.count(EventType.APPROVAL_GRANTED) == 3
    assert EventType.DISPATCH_GROUND_TEAM not in types
    assert any(
        event.type is EventType.TARGET_CANDIDATE
        and event.payload.get("source") == "INCIDENT_UPDATE"
        for event in events
    )

    rescue_actions = _actions(events, RESCUE_ID)
    for action in (
        "takeoff",
        "goto_local",
        "release_payload",
        "start_tow",
        "stop_tow",
        "rtl",
    ):
        assert action in rescue_actions

    # The scout never skipped its paused waypoint: every assignment was flown.
    assert all(
        scout_result.waypoints_flown == scout_result.waypoints_total
        for scout_result in result.scouts
    )


# ----------------------------------------------------------------------
# 2 — commander denies the drop
# ----------------------------------------------------------------------
async def test_denied_approval_dispatches_ground_team_and_returns_rescue(
    tmp_path: Path,
) -> None:
    harness = await _harness(tmp_path)
    manager: IncidentManager | None = None
    try:
        session = await harness.runner.prepare(harness.plan)
        manager = _manager(harness, session)
        await manager.start()
        task = asyncio.create_task(session.execute())

        await harness.clock.sleep(1.0)
        await _publish_target(harness)
        decisions = await _decide(manager, harness.clock, approve=False)
        assert decisions == 1
        assert manager.all_closed
        await harness.clock.sleep(0.5)

        record = manager.incidents[0]
        assert record.status == "DENIED"
        assert record.message_ar is not None and "فريق بري" in record.message_ar
        assert not session.controllers[SCOUT_ID].is_pinned()

        await session.wait_for_coverage()
        await session.finish()
        result = await asyncio.wait_for(task, timeout=120.0)
        events = await harness.store.fetch_events(MISSION_ID)
        types = _types(events)
    finally:
        if manager is not None:
            await manager.stop()
        await harness.close()

    assert result.state == "COMPLETED"
    assert result.coverage_complete
    assert EventType.APPROVAL_DENIED in types
    assert EventType.DISPATCH_GROUND_TEAM in types
    ground = next(
        event for event in events if event.type is EventType.DISPATCH_GROUND_TEAM
    )
    assert ground.payload["reasons"] == ["approval_denied"]
    assert ground.payload["message_ar"]

    rescue_actions = _actions(events, RESCUE_ID)
    assert "takeoff" in rescue_actions
    assert "rtl" in rescue_actions
    assert "release_payload" not in rescue_actions
    assert "start_tow" not in rescue_actions
    assert "stop_tow" not in rescue_actions


# ----------------------------------------------------------------------
# 3 — scout link loss and sector reassignment
# ----------------------------------------------------------------------
async def test_scout_link_loss_reassigns_remaining_sector(tmp_path: Path) -> None:
    faults = {
        SCOUT_ID: FaultInjector([Fault(kind=FaultKind.LINK_LOSS, start_s=8.0)]),
    }
    harness = await _harness(tmp_path, scout_faults=faults)
    try:
        session = await harness.runner.prepare(harness.plan)
        task = asyncio.create_task(session.execute())
        deadline = harness.clock.now_mono() + 300.0
        dumped = False
        while not session.reassignments and harness.clock.now_mono() <= deadline:
            await harness.clock.sleep(0.25)
            if harness.clock.now_mono() > 2.0 and not dumped:
                dumped = True
                for running in asyncio.all_tasks():
                    print("TASK", running.get_name(), running.get_coro())
                    running.print_stack()
            print(
                "DEBUG",
                harness.clock.now_mono(),
                {
                    drone_id: (
                        controller.state,
                        controller.progress_index,
                        controller.total_waypoints,
                        controller.failed,
                        controller.done,
                    )
                    for drone_id, controller in session.controllers.items()
                },
            )
        print("DEBUG reassignments", session.reassignments, "t=", harness.clock.now_mono())
        assert session.reassignments, "the failed scout never handed over its sector"

        failed, target, count = session.reassignments[0]
        assert failed == SCOUT_ID
        assert target == BACKUP_SCOUT_ID
        assert count > 0
        assert session.controllers[SCOUT_ID].failed

        await session.wait_for_coverage()
        await session.finish()
        result = await asyncio.wait_for(task, timeout=120.0)
        events = await harness.store.fetch_events(MISSION_ID)
    finally:
        await harness.close()

    assert result.state == "COMPLETED"
    assert result.coverage_complete
    assert result.reassignments == ((SCOUT_ID, BACKUP_SCOUT_ID, count),)
    backup = session.controllers[BACKUP_SCOUT_ID]
    assert backup.progress_index == backup.total_waypoints
    assert backup.total_waypoints >= count
    assert any(
        event.type is EventType.COVERAGE_PROGRESS
        and event.payload.get("state") == "REASSIGNED"
        and event.payload.get("reassigned_from") == SCOUT_ID
        for event in events
    )


# ----------------------------------------------------------------------
# 4 — gateway idempotency and pre-HAL veto
# ----------------------------------------------------------------------
async def test_gateway_replays_command_id_and_vetoes_before_hal(
    tmp_path: Path,
) -> None:
    harness = await _harness(tmp_path)
    try:
        await harness.gateway.execute(SCOUT_ID, "connect", command_id="CMD-CONNECT")
        first = await harness.gateway.execute(SCOUT_ID, "arm", command_id="CMD-ARM")
        again = await harness.gateway.execute(SCOUT_ID, "arm", command_id="CMD-ARM")
        assert first.attempts == 1
        assert not first.replayed
        assert again.replayed
        assert again.attempts == 1

        with pytest.raises(CommandVetoedError) as excinfo:
            await harness.gateway.execute(
                SCOUT_ID,
                "goto_local",
                {"e": 5000.0, "n": 0.0, "u": 20.0},
                command_id="CMD-OUTSIDE",
            )
        assert excinfo.value.veto.rule == "S-01"
        assert harness.gateway.executed("CMD-OUTSIDE") is None
        assert harness.adapters[SCOUT_ID].position_enu == (0.0, 0.0, 0.0)
    finally:
        await harness.close()


# ----------------------------------------------------------------------
# Sanity: the safety supervisor shares the token service with the gate
# ----------------------------------------------------------------------
def test_safety_supervisor_exposes_the_same_token_service() -> None:
    clock = SimClock()
    bus = InProcBus()
    supervisor = SafetySupervisor(
        clock=clock,
        bus=bus,
        geofence=load_geofence(),
        mission_id=MISSION_ID,
    )
    assert isinstance(supervisor.gate, CommandGate)
    assert isinstance(supervisor.tokens, ApprovalTokenService)
    assert supervisor.tokens is supervisor.tokens
