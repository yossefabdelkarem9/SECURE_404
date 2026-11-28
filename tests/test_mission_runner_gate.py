"""A3-fix: MissionRunner routes all flight commands through FleetGateway / CommandGate."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from aegis.adapters import SimLiteAdapter
from aegis.contracts import (
    ActionType,
    ApprovalLevel,
    CoverageSpec,
    EventType,
    MissionPlan,
    MissionType,
    PlanArea,
    PlanConstraints,
    PlanStep,
    Vec3,
)
from aegis.core import EventStore, InProcBus, SimClock
from aegis.core.safety_supervisor import (
    CommandGate,
    DroneSnapshot,
    GeofenceRule,
    WorldView,
)
from aegis.core.world_config import GeofenceConfig
from aegis.orchestration import CommandVetoedError, MissionRunner

MISSION_ID = "M-GATE-001"
DRONE_ID = "SCOUT_01"


def _plan(*, east: float = 50.0, alt: float = 10.0) -> MissionPlan:
    return MissionPlan(
        mission_id=MISSION_ID,
        command_raw="gate test",
        mission_type=MissionType.SAR,
        area=PlanArea(
            zone_id="east_coast",
            polygon_enu=[(0.0, 0.0), (120.0, 0.0), (120.0, 120.0), (0.0, 120.0)],
        ),
        constraints=PlanConstraints(
            min_alt_m=5.0,
            max_alt_m=30.0,
            geofence="east_coast_box",
            approval_level=ApprovalLevel.L1,
        ),
        coverage=CoverageSpec(
            altitude_m=10.0,
            overlap=0.2,
            speed_ms=8.0,
            min_scouts=1,
            max_scouts=1,
        ),
        steps=[
            PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": alt}),
            PlanStep(
                id=2,
                action=ActionType.GOTO,
                params={"e": east, "n": 50.0, "u": alt},
            ),
            PlanStep(id=3, action=ActionType.RETURN_TO_LAUNCH),
            PlanStep(id=4, action=ActionType.LAND),
        ],
    )


def _gate_and_world(
    clock: SimClock,
    adapter: SimLiteAdapter,
    *,
    max_e: float = 120.0,
) -> tuple[CommandGate, WorldView, DroneSnapshot]:
    geofence = GeofenceConfig(
        boundary_enu=[
            (0.0, 0.0),
            (max_e, 0.0),
            (max_e, 120.0),
            (0.0, 120.0),
        ],
        min_alt_m=0.0,
        max_alt_m=30.0,
    )
    snap = DroneSnapshot(
        drone_id=DRONE_ID,
        capabilities=adapter.capabilities,
        pos_enu=Vec3(e=0.0, n=0.0, u=0.0),
        battery_pct=100.0,
        last_heartbeat_mono=clock.now_mono(),
    )
    world = WorldView(
        now_mono=clock.now_mono(),
        drones={DRONE_ID: snap},
        geofence=geofence,
        mission_id=MISSION_ID,
    )
    gate = CommandGate([GeofenceRule()], lambda: world)
    return gate, world, snap


async def test_mission_runner_checks_command_gate_for_every_flight_command(
    tmp_path: Path,
) -> None:
    clock = SimClock()
    bus = InProcBus()
    store = EventStore(tmp_path / "gate_ok.db", bus=bus)
    await store.connect()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    gate, world, snap = _gate_and_world(clock, adapter)
    gate.check = MagicMock(wraps=gate.check)  # type: ignore[method-assign]

    runner = MissionRunner(
        bus=bus,
        store=store,
        clock=clock,
        adapters={DRONE_ID: adapter},
        gate=gate,
        world=lambda: world,
        snapshots=lambda _did: snap,
    )
    try:
        result = await runner.run(_plan(), drone_id=DRONE_ID)
        assert result.state == "COMPLETED"
        # takeoff, goto_local, rtl, land -> 4 gated flight commands
        assert gate.check.call_count == 4
    finally:
        await runner.close()
        await store.close()
        await bus.close()


async def test_mission_runner_veto_blocks_adapter_call(tmp_path: Path) -> None:
    clock = SimClock()
    bus = InProcBus()
    store = EventStore(tmp_path / "gate_veto.db", bus=bus)
    await store.connect()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    adapter.goto_local = MagicMock(wraps=adapter.goto_local)  # type: ignore[method-assign]

    gate, world, snap = _gate_and_world(clock, adapter, max_e=120.0)
    runner = MissionRunner(
        bus=bus,
        store=store,
        clock=clock,
        adapters={DRONE_ID: adapter},
        gate=gate,
        world=lambda: world,
        snapshots=lambda _did: snap,
    )
    try:
        # east=200.0 is outside geofence max_e=120.0 -> CommandGate must veto
        with pytest.raises(CommandVetoedError):
            await runner.run(_plan(east=200.0), drone_id=DRONE_ID)

        assert adapter.goto_local.call_count == 0
        events = await store.fetch_events(MISSION_ID)
        types = [ev.type for ev in events]
        assert EventType.SAFETY_VETO in types
        mission_events = [
            ev for ev in events if ev.type is EventType.MISSION_STATE_CHANGED
        ]
        assert mission_events[-1].payload["state"] == "FAILED"
    finally:
        await runner.close()
        await store.close()
        await bus.close()
