"""A2: Tests for DroneFSM, guards, §5.3 command matrix, and Hypothesis state machine."""

from __future__ import annotations

import pytest
from hypothesis import settings
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from hypothesis.strategies import sampled_from

from aegis.contracts import Envelope, EventType
from aegis.core.drone_fsm import (
    FLIGHT_STATES,
    GROUND_STATES,
    TRANSITIONS,
    DroneContext,
    DroneEvent,
    DroneFSM,
    DroneState,
    InvalidDroneTransitionError,
    can_accept,
)

ALL_COMMANDS = (
    "arm",
    "takeoff",
    "goto_local",
    "set_velocity",
    "release_payload",
    "start_tow",
    "stop_tow",
    "rtl",
    "land",
    "kill",
)


def _full_ctx(**overrides: object) -> DroneContext:
    defaults: dict[str, object] = {
        "drone_id": "RESCUE_01",
        "supports": frozenset(
            {
                "arm",
                "takeoff",
                "goto_local",
                "set_velocity",
                "release_payload",
                "start_tow",
                "stop_tow",
                "rtl",
                "land",
                "kill",
            }
        ),
        "has_capabilities": True,
        "battery_pct": 90.0,
        "min_battery_pct": 20.0,
        "imu_healthy": True,
        "link_stable": True,
        "geofence_loaded": True,
        "home_set": True,
        "payload_healthy": True,
        "requires_payload_check": True,
        "safety_approved": True,
        "altitude_reached": True,
        "at_sector_entry": True,
        "is_grid_scan": True,
        "hover_and_track_policy": True,
        "has_camera": True,
        "has_visual_servoing": True,
        "is_rescue_unit": True,
        "within_target_sigma": True,
        "altitude_m": 6.0,
        "max_drop_alt_m": 10.0,
        "target_confirmed_age_s": 1.0,
        "has_approval_token": True,
        "victim_grab_confirmed": True,
        "has_tow_hook": True,
        "shore_point_set": True,
        "tow_energy_feasible": True,
        "wind_within_limit": True,
        "within_shore_radius": True,
        "tow_abort_triggered": True,
        "heartbeat_age_s": 12.0,
        "link_rtl_s": 10.0,
    }
    defaults.update(overrides)
    return DroneContext(**defaults)  # type: ignore[arg-type]


def test_all_spec_5_1_states_exist() -> None:
    expected = {
        "DISCONNECTED",
        "IDLE",
        "PREFLIGHT",
        "ARMED",
        "TAKEOFF",
        "HOVERING",
        "TRANSIT",
        "SCANNING",
        "ORBITING",
        "TRACKING",
        "ON_SCENE",
        "DROPPING",
        "TOWING",
        "RELEASING",
        "RTL",
        "LANDING",
        "LANDED",
        "HOLD",
        "LINK_LOST",
        "FAULT",
        "ABORTING",
    }
    assert {s.value for s in DroneState} == expected
    assert len(TRANSITIONS) >= 40


def test_towing_entry_exit_and_abort_paths() -> None:
    ctx = _full_ctx()
    fsm = DroneFSM("RESCUE_01")
    for ev in (
        DroneEvent.CONNECT,
        DroneEvent.PREFLIGHT_START,
        DroneEvent.ARM,
        DroneEvent.TAKEOFF,
        DroneEvent.TAKEOFF_COMPLETE,
        DroneEvent.GOTO,
        DroneEvent.ARRIVE_SCENE,
        DroneEvent.DROP_APPROVED,
        DroneEvent.DROP_ACK,
        DroneEvent.TOW_APPROVED,
    ):
        fsm.fire(ev, ctx)
    assert fsm.state is DroneState.TOWING

    # Normal shore release path
    fsm.fire(DroneEvent.ARRIVE_SHORE, ctx)
    assert fsm.state is DroneState.RELEASING
    fsm.fire(DroneEvent.RELEASE_DONE, ctx)
    assert fsm.state is DroneState.RTL

    # Abort path from TOWING -> HOLD
    fsm2 = DroneFSM("RESCUE_01")
    for ev in (
        DroneEvent.CONNECT,
        DroneEvent.PREFLIGHT_START,
        DroneEvent.ARM,
        DroneEvent.TAKEOFF,
        DroneEvent.TAKEOFF_COMPLETE,
        DroneEvent.GOTO,
        DroneEvent.ARRIVE_SCENE,
        DroneEvent.TOW_APPROVED,
        DroneEvent.TOW_ABORT,
    ):
        fsm2.fire(ev, ctx)
    assert fsm2.state is DroneState.HOLD


def test_guards_block_unsafe_arm_drop_and_tow() -> None:
    fsm = DroneFSM("RESCUE_01")
    ctx = _full_ctx(battery_pct=10.0)
    fsm.fire(DroneEvent.CONNECT, ctx)
    fsm.fire(DroneEvent.PREFLIGHT_START, ctx)
    with pytest.raises(InvalidDroneTransitionError):
        fsm.fire(DroneEvent.ARM, ctx)

    # Drop guard rejects stale confirmation (> 5 s)
    fsm_drop = DroneFSM("RESCUE_01")
    ok_ctx = _full_ctx()
    for ev in (
        DroneEvent.CONNECT,
        DroneEvent.PREFLIGHT_START,
        DroneEvent.ARM,
        DroneEvent.TAKEOFF,
        DroneEvent.TAKEOFF_COMPLETE,
        DroneEvent.GOTO,
        DroneEvent.ARRIVE_SCENE,
    ):
        fsm_drop.fire(ev, ok_ctx)
    stale_ctx = _full_ctx(target_confirmed_age_s=6.0)
    with pytest.raises(InvalidDroneTransitionError):
        fsm_drop.fire(DroneEvent.DROP_APPROVED, stale_ctx)

    # Tow guard rejects unconfirmed victim grab
    no_grab_ctx = _full_ctx(victim_grab_confirmed=False)
    with pytest.raises(InvalidDroneTransitionError):
        fsm_drop.fire(DroneEvent.TOW_APPROVED, no_grab_ctx)


def test_can_accept_matrix_all_states_and_commands() -> None:
    ctx = _full_ctx()
    goto_allowed = {
        DroneState.HOVERING,
        DroneState.TRANSIT,
        DroneState.SCANNING,
        DroneState.TRACKING,
        DroneState.ORBITING,
        DroneState.ON_SCENE,
    }
    for state in DroneState:
        # kill is accepted in every state
        ok_kill, _ = can_accept(state, "kill", ctx)
        assert ok_kill, f"kill must be accepted in {state}"

        # goto_local / set_velocity
        ok_goto, _ = can_accept(state, "goto_local", ctx)
        assert ok_goto is (state in goto_allowed), f"goto_local mismatch in {state}"

        # takeoff: ARMED only
        ok_takeoff, _ = can_accept(state, "takeoff", ctx)
        assert ok_takeoff is (state is DroneState.ARMED)

        # release_payload: DROPPING only
        ok_drop, _ = can_accept(state, "release_payload", ctx)
        assert ok_drop is (state is DroneState.DROPPING)

        # start_tow: ON_SCENE only
        ok_tow, _ = can_accept(state, "start_tow", ctx)
        assert ok_tow is (state is DroneState.ON_SCENE)

        # FAULT: only rtl, land, kill
        if state is DroneState.FAULT:
            for cmd in ALL_COMMANDS:
                ok, _ = can_accept(state, cmd, ctx)
                assert ok is (cmd in {"rtl", "land", "kill"})

        # Ground states reject goto
        if state in GROUND_STATES:
            ok_g, _ = can_accept(state, "goto_local", ctx)
            assert not ok_g

        # Flight states accept rtl and land
        if state in FLIGHT_STATES:
            assert can_accept(state, "rtl", ctx)[0]
            assert can_accept(state, "land", ctx)[0]


def test_can_accept_checks_capabilities_and_approval() -> None:
    no_cap_ctx = _full_ctx(supports=frozenset({"arm", "takeoff", "rtl", "land", "kill"}))
    assert not can_accept(DroneState.HOVERING, "goto_local", no_cap_ctx)[0]

    no_token_ctx = _full_ctx(has_approval_token=False)
    assert not can_accept(DroneState.DROPPING, "release_payload", no_token_ctx)[0]
    assert not can_accept(DroneState.ON_SCENE, "start_tow", no_token_ctx)[0]


def test_drone_fsm_from_events_replay() -> None:
    events = [
        Envelope(
            event_id="00000001-0000-7000-8000-000000000001",
            seq=1,
            ts_utc="2026-11-27T00:00:00+00:00",
            ts_mono=1.0,
            mission_id="M1",
            source="SCOUT_01",
            type=EventType.DRONE_STATE_CHANGED,
            payload={"drone_id": "SCOUT_01", "from": "DISCONNECTED", "to": "IDLE"},
        ),
        Envelope(
            event_id="00000001-0000-7000-8000-000000000002",
            seq=2,
            ts_utc="2026-11-27T00:00:01+00:00",
            ts_mono=2.0,
            mission_id="M1",
            source="SCOUT_01",
            type=EventType.DRONE_STATE_CHANGED,
            payload={"drone_id": "SCOUT_01", "from": "IDLE", "to": "PREFLIGHT"},
        ),
    ]
    fsm = DroneFSM.from_events("SCOUT_01", events)
    assert fsm.state is DroneState.PREFLIGHT
    assert len(fsm.history) == 2
    assert fsm.history[1].ts_mono == 2.0


class _DroneFSMMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.fsm = DroneFSM("HYP_01")
        self.ctx = _full_ctx(drone_id="HYP_01")

    @rule(event=sampled_from(list(DroneEvent)))
    def step_event(self, event: DroneEvent) -> None:
        if self.fsm.can(event, self.ctx):
            self.fsm.fire(event, self.ctx)

    @rule(cmd=sampled_from(ALL_COMMANDS))
    def check_command(self, cmd: str) -> None:
        allowed, reason = can_accept(self.fsm.state, cmd, self.ctx)
        assert isinstance(allowed, bool)
        assert isinstance(reason, str)
        if self.fsm.state is DroneState.IDLE and cmd == "goto_local":
            assert not allowed
        if self.fsm.state is DroneState.HOVERING and cmd == "goto_local":
            assert allowed

    @invariant()
    def state_is_always_defined(self) -> None:
        assert isinstance(self.fsm.state, DroneState)
        assert (self.fsm.state in FLIGHT_STATES) or (
            self.fsm.state in GROUND_STATES
        ) or (
            self.fsm.state
            in {
                DroneState.HOLD,
                DroneState.LINK_LOST,
                DroneState.FAULT,
                DroneState.ABORTING,
                DroneState.RTL,
                DroneState.LANDING,
            }
        )


TestDroneFSMStateMachine = _DroneFSMMachine.TestCase
TestDroneFSMStateMachine.settings = settings(max_examples=40, stateful_step_count=25)
