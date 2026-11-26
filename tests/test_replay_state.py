"""Task 2.4 — ``EventStore.replay()`` reproduces the exact ``MissionFSM`` state.

The promise of event sourcing (§7.3) is that the durable log is the only
source of truth: replaying a mission's stored events through a *fresh* FSM must
produce the same final state **and** the same transition history as the live
FSM that watched the run happen.  Timestamps are part of that history, so the
comparison also proves that ``replay`` preserves ``ts_mono`` exactly.

Two scenarios are covered: a mission that completes, and one that fails
mid-plan.  Both are compared live-vs-replay.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.adapters import SimLiteAdapter
from aegis.contracts import (
    ActionType,
    ApprovalLevel,
    CoverageSpec,
    MissionPlan,
    MissionType,
    PlanArea,
    PlanConstraints,
    PlanStep,
)
from aegis.core import (
    EventStore,
    InProcBus,
    MissionFSM,
    MissionState,
    MissionTransition,
    SimClock,
)
from aegis.orchestration import MissionRunError, MissionRunner

MISSION_ID = "M-REPLAY-001"
DRONE_ID = "SCOUT_01"


def _plan(*, failing: bool = False) -> MissionPlan:
    steps = [
        PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": 10.0}),
        PlanStep(
            id=2,
            action=ActionType.GOTO,
            params={"e": 40.0, "n": 40.0, "u": 10.0},
        ),
        PlanStep(id=3, action=ActionType.RETURN_TO_LAUNCH),
        PlanStep(id=4, action=ActionType.LAND),
    ]
    if failing:
        # ORBIT is a valid plan action but outside the walking-skeleton runner,
        # so execution fails after RUNNING was announced.
        steps = [PlanStep(id=1, action=ActionType.ORBIT)]
    return MissionPlan(
        mission_id=MISSION_ID,
        command_raw="replay determinism check",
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
        steps=steps,
    )


async def _run_live(
    db_path: Path, *, failing: bool
) -> tuple[MissionState, tuple[MissionTransition, ...]]:
    """Run one mission with a live FSM subscribed to every event."""
    clock = SimClock()
    bus = InProcBus()
    store = EventStore(db_path, bus=bus)
    await store.connect()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    runner = MissionRunner(
        bus=bus, store=store, clock=clock, adapters={DRONE_ID: adapter}
    )

    live = MissionFSM(MISSION_ID)
    subscription = bus.subscribe("*", live.handle, qsize=100_000, lossy=False)
    try:
        if failing:
            with pytest.raises(MissionRunError):
                await runner.run(_plan(failing=True), drone_id=DRONE_ID)
        else:
            result = await runner.run(_plan(), drone_id=DRONE_ID)
            assert result.state == "COMPLETED"
        await subscription.queue.join()
        return live.state, live.history
    finally:
        await runner.close()
        await subscription.close()


async def _replay_into_fresh_fsm(
    db_path: Path,
) -> tuple[MissionState, tuple[MissionTransition, ...], list[str]]:
    """Replay the stored mission into a brand-new bus and FSM."""
    # The store is reopened so replay reads only what was persisted.
    store = EventStore(db_path)
    await store.connect()

    replay_bus = InProcBus()
    replay_clock = SimClock()
    replay = MissionFSM(MISSION_ID)
    subscription = replay_bus.subscribe("*", replay.handle, qsize=100_000, lossy=False)
    try:
        replayed = await store.replay(
            MISSION_ID, 5.0, bus=replay_bus, clock=replay_clock
        )
        await subscription.queue.join()
        return (
            replay.state,
            replay.history,
            [event.event_id for event in replayed],
        )
    finally:
        await subscription.close()
        await replay_bus.close()
        await store.close()


async def test_replay_reproduces_the_exact_mission_fsm_state(tmp_path: Path) -> None:
    db_path = tmp_path / "replay.db"
    live_state, live_history = await _run_live(db_path, failing=False)

    # The runner announces RUNNING then COMPLETED; COMPLETED means the work is
    # done, which the FSM records as COMPLETING (reporting comes later).
    assert live_state is MissionState.COMPLETING
    assert [transition.to_state for transition in live_history] == [
        MissionState.VALIDATING,
        MissionState.AWAITING_APPROVAL,
        MissionState.APPROVED,
        MissionState.RUNNING,
        MissionState.COMPLETING,
    ]

    replay_state, replay_history, replayed_ids = await _replay_into_fresh_fsm(db_path)

    assert replay_state is live_state
    assert replay_history == live_history
    assert len(replayed_ids) == len(set(replayed_ids))


async def test_replay_reproduces_a_failed_mission(tmp_path: Path) -> None:
    db_path = tmp_path / "replay_failed.db"
    live_state, live_history = await _run_live(db_path, failing=True)
    assert live_state is MissionState.FAILED

    replay_state, replay_history, _ = await _replay_into_fresh_fsm(db_path)
    assert replay_state is live_state
    assert replay_history == live_history


async def test_replay_preserves_the_event_order(tmp_path: Path) -> None:
    """Replay republishes the stored events in insertion order, unchanged."""
    db_path = tmp_path / "replay_order.db"
    clock = SimClock()
    bus = InProcBus()
    store = EventStore(db_path, bus=bus)
    await store.connect()
    adapter = SimLiteAdapter(DRONE_ID, clock=clock, bus=bus)
    runner = MissionRunner(
        bus=bus, store=store, clock=clock, adapters={DRONE_ID: adapter}
    )
    try:
        await runner.run(_plan(), drone_id=DRONE_ID)
        stored = await store.fetch_events(MISSION_ID)
    finally:
        await runner.close()

    replay_bus = InProcBus()
    try:
        replayed = await store.replay(MISSION_ID, 5.0, bus=replay_bus, clock=SimClock())
    finally:
        await replay_bus.close()
        await store.close()
        await bus.close()

    assert [event.event_id for event in replayed] == [
        event.event_id for event in stored
    ]
    assert [event.ts_mono for event in replayed] == [
        event.ts_mono for event in stored
    ]
