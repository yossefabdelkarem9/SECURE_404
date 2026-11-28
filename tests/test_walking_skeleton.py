"""Task 1.4 — the walking skeleton, end to end.

One operator sentence → ``MissionIntent`` → fixed ``MissionPlan`` →
``SimLiteAdapter`` commands → events → SQLite.  The test asserts the full
event sequence is present and chronologically ordered, and that replaying
the mission reproduces it exactly.
"""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from aegis.adapters import SimLiteAdapter
from aegis.cognitive import MockProvider
from aegis.contracts import (
    AckStatus,
    ActionType,
    ApprovalLevel,
    AreaKind,
    CoverageSpec,
    Envelope,
    EventType,
    IntentType,
    MissionPlan,
    MissionType,
    OnDetection,
    PlanArea,
    PlanConstraints,
    PlanStep,
    TargetClass,
    UnsupportedCapability,
)
from aegis.core import EventStore, InProcBus, SimClock
from aegis.orchestration import MissionRunner

COMMAND = "امسح الساحل الشرقي ولو في حد بيغرق ابعت إنقاذ"
MISSION_ID = "M-WALK-001"
DRONE_ID = "SCOUT_01"

EXPECTED_ACTIONS = [
    "connect",
    "arm",
    "takeoff",
    "goto_local",
    "goto_local",
    "rtl",
    "land",
]


def _walking_plan() -> MissionPlan:
    """The fixed plan the walking skeleton executes (no compiler yet)."""
    return MissionPlan(
        mission_id=MISSION_ID,
        command_raw=COMMAND,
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
            max_scouts=2,
        ),
        steps=[
            PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": 10.0}),
            PlanStep(id=2, action=ActionType.GOTO, params={"e": 50.0, "n": 50.0, "u": 10.0}),
            PlanStep(
                id=3,
                action=ActionType.GOTO,
                params={"e": 80.0, "n": 0.0, "u": 12.0, "yaw": 1.57},
            ),
            PlanStep(id=4, action=ActionType.RETURN_TO_LAUNCH),
            PlanStep(id=5, action=ActionType.LAND),
        ],
    )


def _payloads(events: list[Envelope], event_type: EventType) -> list[dict[str, Any]]:
    return [event.payload for event in events if event.type is event_type]


async def _run_mission(db_path: Path) -> list[dict[str, Any]]:
    """Run the walking skeleton once and return the stored events."""
    clock = SimClock()
    bus = InProcBus()
    store = EventStore(db_path, bus=bus)
    await store.connect()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    runner = MissionRunner(bus=bus, store=store, clock=clock, adapters={DRONE_ID: adapter})
    try:
        await runner.run(_walking_plan(), drone_id=DRONE_ID)
        events = await store.fetch_events(MISSION_ID)
        return [event.model_dump(mode="json") for event in events]
    finally:
        await runner.close()
        await store.close()
        await bus.close()


async def test_walking_skeleton_end_to_end(tmp_path: Path) -> None:
    clock = SimClock()
    bus = InProcBus()
    db_path = tmp_path / "walking.db"
    store = EventStore(db_path, bus=bus)
    await store.connect()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    runner = MissionRunner(bus=bus, store=store, clock=clock, adapters={DRONE_ID: adapter})
    provider = MockProvider()

    try:
        # 1. The Arabic sentence becomes a coordinate-free intent.
        intent = await provider.parse_intent(COMMAND)
        assert intent.intent is IntentType.SAR
        assert intent.area.kind is AreaKind.NAMED_ZONE
        assert intent.area.name == "EAST_COAST_A"
        assert TargetClass.DROWNING_PERSON in intent.targets
        assert intent.on_detection is OnDetection.DISPATCH_RESCUE
        assert intent.clarification is None

        # 2. The fixed plan runs on the adapter through the HAL.
        plan = _walking_plan()
        result = await runner.run(plan, drone_id=DRONE_ID)

        assert result.state == "COMPLETED"
        assert result.steps_executed == len(plan.steps)
        assert len(result.commands) == len(EXPECTED_ACTIONS)
        assert all(ack.status is AckStatus.OK for ack in result.commands)

        # 3. Every event of the run is durably stored, in chronological order.
        events = await store.fetch_events(MISSION_ID)
        assert events
        assert await store.count_events(MISSION_ID) == len(events)
        assert all(event.mission_id == MISSION_ID for event in events)
        assert [event.ts_mono for event in events] == sorted(
            event.ts_mono for event in events
        )

        assert events[0].type is EventType.MISSION_STATE_CHANGED
        assert events[0].payload["state"] == "RUNNING"
        assert events[-1].type is EventType.MISSION_STATE_CHANGED
        assert events[-1].payload["state"] == "COMPLETED"

        # 4. The command sequence is complete and every command is acked.
        sent = _payloads(events, EventType.COMMAND_SENT)
        assert [payload["action"] for payload in sent] == EXPECTED_ACTIONS

        sent_index: dict[str, int] = {}
        acked_index: dict[str, int] = {}
        for index, event in enumerate(events):
            if event.type is EventType.COMMAND_SENT:
                sent_index[event.payload["command_id"]] = index
            elif event.type is EventType.COMMAND_ACKED:
                acked_index[event.payload["command_id"]] = index

        assert set(sent_index) == set(acked_index)
        for command_id, sent_at in sent_index.items():
            assert sent_at < acked_index[command_id]

        acked = _payloads(events, EventType.COMMAND_ACKED)
        assert {payload["status"] for payload in acked} == {"OK"}
        assert all(
            event.correlation_id == event.payload["command_id"]
            for event in events
            if event.type is EventType.COMMAND_ACKED
        )

        # 5. The drone reported its state machine and telemetry on the bus.
        transitions = [
            payload["to"] for payload in _payloads(events, EventType.DRONE_STATE_CHANGED)
        ]
        assert transitions[0] == "CONNECTED"
        assert transitions[-1] == "DISCONNECTED"
        for state in ("ARMED", "TAKEOFF", "HOVERING", "TRANSIT", "RTL", "LANDING", "LANDED"):
            assert state in transitions

        telemetry = _payloads(events, EventType.TELEMETRY)
        assert len(telemetry) >= 20
        assert {payload["drone_id"] for payload in telemetry} == {DRONE_ID}

        altitudes = [payload["pos_enu"]["u"] for payload in telemetry]
        assert max(altitudes) == pytest.approx(12.0, abs=0.1)
        assert min(altitudes) == pytest.approx(0.0, abs=0.01)
        assert telemetry[-1]["battery_pct"] < 100.0

        # 6. Replay rebuilds the same sequence from SQLite alone.
        replay_bus = InProcBus()
        try:
            replayed = await store.replay(MISSION_ID, 5.0, bus=replay_bus, clock=SimClock())
        finally:
            await replay_bus.close()
        assert [event.event_id for event in replayed] == [event.event_id for event in events]
    finally:
        await runner.close()
        await store.close()
        await bus.close()

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT state FROM missions WHERE mission_id = ?", (MISSION_ID,)
        ).fetchone()
    assert row == ("COMPLETED",)


async def test_two_runs_produce_identical_event_logs(tmp_path: Path) -> None:
    """Determinism: same scenario, same clock → byte-identical event log."""
    first = await _run_mission(tmp_path / "first.db")
    second = await _run_mission(tmp_path / "second.db")
    assert first == second


async def test_adapter_is_honest_about_capabilities() -> None:
    clock = SimClock()
    bus = InProcBus()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    try:
        # Unconnected and unarmed commands are rejected, never faked.
        ack = await adapter.takeoff(10.0)
        assert ack.status is AckStatus.REJECTED
        assert "not connected" in (ack.reason or "")

        # An undeclared capability raises instead of returning a fake OK.
        with pytest.raises(UnsupportedCapability):
            await adapter.set_velocity_body(1.0, 0.0, 0.0, 0.0)

        await adapter.connect()
        ack = await adapter.takeoff(10.0)
        assert ack.status is AckStatus.REJECTED
        assert "ARMED" in (ack.reason or "")

        assert (await adapter.arm()).status is AckStatus.OK
        assert (await adapter.takeoff(10.0)).status is AckStatus.OK
        assert adapter.position_enu[2] == pytest.approx(10.0, abs=0.05)
        assert adapter.state == "HOVERING"
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_telemetry_iterator_yields_samples() -> None:
    clock = SimClock()
    bus = InProcBus()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    await adapter.connect()
    try:
        async with contextlib.aclosing(adapter.telemetry()) as stream:
            first = await anext(stream)
            second = await anext(stream)
        assert first.drone_id == DRONE_ID
        assert first.ts_mono == 0.0
        assert second.ts_mono > first.ts_mono
        assert second.pos_enu is not None
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_mock_provider_asks_for_clarification_without_a_zone() -> None:
    intent = await MockProvider().parse_intent("امسح المنطقة كلها")
    assert intent.intent is IntentType.AREA_SEARCH
    assert intent.area.kind is AreaKind.UNSPECIFIED
    assert intent.area.name is None
    assert intent.clarification is not None


async def test_mock_provider_normalizes_arabic_diacritics() -> None:
    intent = await MockProvider().parse_intent("اِمْسَحْ السَّاحِل الشَّرْقِيّ")
    assert intent.area.name == "EAST_COAST_A"
    assert intent.intent is IntentType.AREA_SEARCH
