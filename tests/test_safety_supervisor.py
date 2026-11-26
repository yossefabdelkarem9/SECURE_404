"""Task 2.3 — safety supervisor and command gate (rules S-01 … S-12).

Each rule gets at least one *injected failure*: a deliberately unsafe world
state or command that must be blocked, plus the recovery path that proves
the rule can be cleared again.  The last two tests drive the real 5 Hz
``asyncio`` loop on a :class:`~aegis.core.SimClock` and check that
interventions and vetoes reach the bus as ``SAFETY_ACTION`` / ``SAFETY_VETO``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

import pytest

from aegis.contracts import (
    Capabilities,
    DroneRole,
    EnergySpec,
    Envelope,
    EventType,
    Vec3,
)
from aegis.core import InProcBus, SimClock
from aegis.core.safety_supervisor import (
    Allow,
    ApprovalRule,
    ApprovalTokenService,
    BatteryRule,
    CapabilityRule,
    CommandGate,
    CommandTTLRule,
    DroneSnapshot,
    FlightCommand,
    GeofenceRule,
    KillRule,
    LinkLossRule,
    Rule,
    SafetyLimits,
    SafetyResponse,
    SafetySupervisor,
    SeparationRule,
    SpeedRule,
    TargetFreshnessRule,
    Veto,
    WatchdogRule,
    WeatherRule,
    WeatherView,
    WorldView,
)
from aegis.core.world_config import GeofenceConfig

GEOFENCE = GeofenceConfig(
    boundary_enu=[
        (-50.0, -50.0),
        (950.0, -50.0),
        (950.0, 450.0),
        (-50.0, 450.0),
    ],
    min_alt_m=0.0,
    max_alt_m=120.0,
)

OUTDOOR_SUPPORTS = frozenset(
    {"arm", "takeoff", "goto_local", "velocity_body", "rtl", "land", "kill"}
)
RESCUE_SUPPORTS = OUTDOOR_SUPPORTS | {
    "release_payload",
    "start_tow",
    "stop_tow",
}
INDOOR_SUPPORTS = frozenset(
    {"attitude_target", "kill", "rtl_descend", "telemetry_attitude"}
)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
def _energy() -> EnergySpec:
    return EnergySpec(
        e_cap_wh=90.0,
        soh=1.0,
        p_hover_w=180.0,
        p_cruise_w=210.0,
        v_cruise_ms=10.0,
        mass_empty_kg=1.2,
        thrust_max_n=30.0,
    )


def _capabilities(**overrides: Any) -> Capabilities:
    payload: dict[str, Any] = {
        "position_source": "sim_truth",
        "has_gps": True,
        "has_baro": True,
        "has_optical_flow": False,
        "has_tof": False,
        "has_imu": True,
        "camera": None,
        "has_payload_drop": False,
        "has_tow_hook": False,
        "supports": OUTDOOR_SUPPORTS,
        "max_speed_ms": 12.0,
        "energy": _energy(),
    }
    payload.update(overrides)
    return Capabilities.model_validate(payload)


def _rescue_capabilities() -> Capabilities:
    return _capabilities(
        has_payload_drop=True,
        has_tow_hook=True,
        supports=RESCUE_SUPPORTS,
        max_speed_ms=10.0,
    )


def _indoor_capabilities() -> Capabilities:
    return _capabilities(
        position_source="none",
        has_gps=False,
        has_baro=False,
        has_imu=True,
        supports=INDOOR_SUPPORTS,
        max_speed_ms=0.5,
        energy=None,
    )


def _snapshot(
    drone_id: str = "SCOUT_01",
    *,
    role: DroneRole = DroneRole.ROLE_SCOUT,
    capabilities: Capabilities | None = None,
    pos_enu: Vec3 | None = None,
    home_enu: tuple[float, float, float] = (0.0, 0.0, 0.0),
    battery_pct: float = 100.0,
    last_heartbeat_mono: float = 0.0,
    state: str = "HOVER",
) -> DroneSnapshot:
    return DroneSnapshot(
        drone_id=drone_id,
        role=role,
        capabilities=_capabilities() if capabilities is None else capabilities,
        pos_enu=Vec3(e=100.0, n=100.0, u=20.0) if pos_enu is None else pos_enu,
        home_enu=home_enu,
        battery_pct=battery_pct,
        last_heartbeat_mono=last_heartbeat_mono,
        state=state,
    )


def _command(
    action: str = "goto_local",
    *,
    command_id: str = "cmd-0001",
    drone_id: str = "SCOUT_01",
    issued_ts_mono: float = 0.0,
    ttl_s: float = 5.0,
    mission_id: str | None = "M-SAFE-1",
    target_enu: tuple[float, float, float] | None = (100.0, 100.0, 20.0),
    altitude_m: float | None = None,
    speed_ms: float | None = None,
    approval_token: str | None = None,
    target_confirmed_ts_mono: float | None = None,
    target_sigma_m: float | None = None,
) -> FlightCommand:
    return FlightCommand(
        command_id=command_id,
        drone_id=drone_id,
        action=action,
        issued_ts_mono=issued_ts_mono,
        ttl_s=ttl_s,
        mission_id=mission_id,
        target_enu=target_enu,
        altitude_m=altitude_m,
        speed_ms=speed_ms,
        approval_token=approval_token,
        target_confirmed_ts_mono=target_confirmed_ts_mono,
        target_sigma_m=target_sigma_m,
    )


def _world(
    *,
    now: float,
    drones: Iterable[DroneSnapshot] = (),
    weather: WeatherView | None = None,
    heartbeat: float | None = None,
) -> WorldView:
    return WorldView(
        now_mono=now,
        geofence=GEOFENCE,
        drones={drone.drone_id: drone for drone in drones},
        weather=weather,
        orchestrator_heartbeat_mono=heartbeat,
        mission_id="M-SAFE-1",
    )


class Harness:
    """A gate wired exactly like :class:`SafetySupervisor` does it."""

    def __init__(self, *, now: float = 0.0) -> None:
        self.now = now
        self.weather: WeatherView | None = None
        self.heartbeat: float | None = 0.0
        self.drones: dict[str, DroneSnapshot] = {}
        self.vetoes: list[Veto] = []
        self.tokens = ApprovalTokenService("unit-test-secret", ttl_s=60.0)
        self.rules: list[Rule] = [
            CommandTTLRule(),
            ApprovalRule(self.tokens),
            CapabilityRule(),
            GeofenceRule(hold_s=2.0),
            BatteryRule(),
            LinkLossRule(hold_s=2.0, rtl_s=10.0),
            SeparationRule(min_horizontal_m=10.0, min_vertical_m=5.0),
            SpeedRule(),
            TargetFreshnessRule(max_age_s=5.0, max_sigma_m=3.0),
            WeatherRule(max_wind_ms=10.0, min_visibility_m=500.0),
            WatchdogRule(timeout_s=3.0),
        ]
        self.gate = CommandGate(self.rules, self.world, on_veto=self.vetoes.append)

    def world(self) -> WorldView:
        return _world(
            now=self.now,
            drones=self.drones.values(),
            weather=self.weather,
            heartbeat=self.heartbeat,
        )

    def add(self, snapshot: DroneSnapshot) -> DroneSnapshot:
        self.drones[snapshot.drone_id] = snapshot
        return snapshot

    def issue_drop_token(self, command: FlightCommand) -> str:
        return self.tokens.issue(
            command_id=command.command_id,
            drone_id=command.drone_id,
            action=command.action,
            now_mono=self.now,
            mission_id=command.mission_id,
        )


def _expect_veto(decision: Any, rule: str) -> Veto:
    assert isinstance(decision, Veto), f"expected a veto, got {decision!r}"
    assert decision.rule == rule
    return decision


# ---------------------------------------------------------------------------
# S-01 — geofence and altitude ceiling
# ---------------------------------------------------------------------------
def test_s01_gate_vetoes_a_target_outside_the_geofence() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    decision = harness.gate.check(
        _command(target_enu=(2000.0, 0.0, 20.0)), drone
    )
    veto = _expect_veto(decision, "S-01")
    assert "outside the geofence" in veto.reason
    assert veto.command_id == "cmd-0001"
    assert veto.drone_id == "SCOUT_01"
    assert harness.vetoes == [veto]


def test_s01_gate_vetoes_a_target_above_the_altitude_ceiling() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    veto = _expect_veto(
        harness.gate.check(_command(target_enu=(100.0, 100.0, 130.0)), drone),
        "S-01",
    )
    assert "max_alt_m" in veto.reason


def test_s01_gate_vetoes_a_takeoff_above_the_altitude_ceiling() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    veto = _expect_veto(
        harness.gate.check(
            _command(action="takeoff", target_enu=None, altitude_m=150.0), drone
        ),
        "S-01",
    )
    assert "takeoff altitude" in veto.reason


def test_s01_gate_allows_a_target_inside_the_fence() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    decision = harness.gate.check(_command(target_enu=(100.0, 100.0, 20.0)), drone)
    assert isinstance(decision, Allow)
    assert harness.vetoes == []


def test_s01_breach_holds_then_returns_to_launch() -> None:
    rule = GeofenceRule(hold_s=2.0)
    outside = _snapshot(pos_enu=Vec3(e=2000.0, n=0.0, u=10.0))

    first = rule.evaluate(_world(now=0.0, drones=[outside]))
    assert [(action.rule, action.action) for action in first] == [
        ("S-01", SafetyResponse.HOLD)
    ]

    second = rule.evaluate(_world(now=2.5, drones=[outside]))
    assert [(action.rule, action.action) for action in second] == [
        ("S-01", SafetyResponse.RTL)
    ]

    # Same verdict twice: no duplicate intervention.
    assert rule.evaluate(_world(now=3.0, drones=[outside])) == []

    # Back inside: the rule forgets the breach, so a new one is reported.
    inside = _snapshot(pos_enu=Vec3(e=100.0, n=100.0, u=10.0))
    assert rule.evaluate(_world(now=4.0, drones=[inside])) == []
    again = rule.evaluate(_world(now=5.0, drones=[outside]))
    assert again[0].action is SafetyResponse.HOLD


# ---------------------------------------------------------------------------
# S-02 — battery
# ---------------------------------------------------------------------------
def test_s02_low_battery_returns_to_launch_then_lands_when_critical() -> None:
    rule = BatteryRule(reserve_pct=20.0, rtl_pct=25.0, crit_pct=12.0)
    low = _snapshot(battery_pct=24.0)
    critical = _snapshot(battery_pct=5.0)

    rtl = rule.evaluate(_world(now=1.0, drones=[low]))
    assert [(action.action, action.drone_id) for action in rtl] == [
        (SafetyResponse.RTL, "SCOUT_01")
    ]
    assert "RTL reserve" in rtl[0].reason

    land = rule.evaluate(_world(now=2.0, drones=[critical]))
    assert [(action.action, action.drone_id) for action in land] == [
        (SafetyResponse.LAND, "SCOUT_01")
    ]
    assert "critical" in land[0].reason


def test_s02_recovered_battery_clears_the_alarm() -> None:
    rule = BatteryRule(reserve_pct=20.0, rtl_pct=25.0, crit_pct=12.0)
    low = _snapshot(battery_pct=24.0)
    assert rule.evaluate(_world(now=1.0, drones=[low]))

    healthy = _snapshot(battery_pct=90.0)
    assert rule.evaluate(_world(now=2.0, drones=[healthy])) == []
    assert rule.evaluate(_world(now=3.0, drones=[low]))[0].action is SafetyResponse.RTL


def test_s02_gate_vetoes_takeoff_below_the_rtl_reserve() -> None:
    harness = Harness()
    drone = harness.add(_snapshot(battery_pct=20.0))
    veto = _expect_veto(
        harness.gate.check(
            _command(action="takeoff", target_enu=None, altitude_m=20.0), drone
        ),
        "S-02",
    )
    assert "return to launch" in veto.reason


def test_s02_energy_model_raises_the_rtl_threshold_with_distance() -> None:
    rule = BatteryRule(reserve_pct=20.0, rtl_pct=25.0, crit_pct=12.0)
    far = _snapshot(pos_enu=Vec3(e=2000.0, n=0.0, u=10.0))
    rtl_pct, _ = rule.thresholds(far)
    assert rtl_pct > 25.0

    harness = Harness()
    drone = harness.add(_snapshot(battery_pct=30.0, pos_enu=far.pos_enu))
    veto = _expect_veto(harness.gate.check(_command(), drone), "S-02")
    assert "RTL reserve" in veto.reason


# ---------------------------------------------------------------------------
# S-03 — link loss
# ---------------------------------------------------------------------------
def test_s03_link_loss_holds_then_returns_to_launch() -> None:
    rule = LinkLossRule(hold_s=2.0, rtl_s=10.0)
    silent = _snapshot(last_heartbeat_mono=0.0)

    held = rule.evaluate(_world(now=3.0, drones=[silent]))
    assert [(action.rule, action.action) for action in held] == [
        ("S-03", SafetyResponse.HOLD)
    ]

    recovered = rule.evaluate(_world(now=11.0, drones=[silent]))
    assert [(action.rule, action.action) for action in recovered] == [
        ("S-03", SafetyResponse.RTL)
    ]


def test_s03_indoor_drone_lands_instead_of_returning() -> None:
    rule = LinkLossRule(hold_s=2.0, rtl_s=10.0)
    indoor = _snapshot(
        "ESP32_01",
        role=DroneRole.ROLE_SCOUT_INDOOR,
        capabilities=_indoor_capabilities(),
        pos_enu=Vec3(e=0.0, n=0.0, u=1.0),
    )
    actions = rule.evaluate(_world(now=11.0, drones=[indoor]))
    assert [(action.drone_id, action.action) for action in actions] == [
        ("ESP32_01", SafetyResponse.LAND)
    ]


def test_s03_gate_vetoes_new_commands_while_the_link_is_lost() -> None:
    harness = Harness(now=3.0)
    drone = harness.add(_snapshot(last_heartbeat_mono=0.0))
    veto = _expect_veto(harness.gate.check(_command(), drone), "S-03")
    assert "link lost" in veto.reason


# ---------------------------------------------------------------------------
# S-04 — command freshness
# ---------------------------------------------------------------------------
def test_s04_gate_vetoes_a_stale_command() -> None:
    harness = Harness(now=10.0)
    drone = harness.add(_snapshot(last_heartbeat_mono=10.0))
    veto = _expect_veto(
        harness.gate.check(_command(issued_ts_mono=0.0, ttl_s=5.0), drone),
        "S-04",
    )
    assert "expired" in veto.reason


def test_s04_gate_vetoes_a_future_dated_command() -> None:
    harness = Harness(now=0.0)
    drone = harness.add(_snapshot())
    veto = _expect_veto(
        harness.gate.check(_command(issued_ts_mono=30.0), drone), "S-04"
    )
    assert "future" in veto.reason


def test_s04_gate_allows_a_fresh_command() -> None:
    harness = Harness(now=1.0)
    drone = harness.add(_snapshot(last_heartbeat_mono=1.0))
    assert isinstance(
        harness.gate.check(_command(issued_ts_mono=0.5), drone), Allow
    )


# ---------------------------------------------------------------------------
# S-05 — inter-drone separation
# ---------------------------------------------------------------------------
def test_s05_gate_vetoes_a_target_too_close_to_another_drone() -> None:
    harness = Harness()
    scout = harness.add(_snapshot("SCOUT_01", pos_enu=Vec3(e=0.0, n=0.0, u=20.0)))
    harness.add(_snapshot("SCOUT_02", pos_enu=Vec3(e=30.0, n=0.0, u=20.0)))
    veto = _expect_veto(
        harness.gate.check(_command(target_enu=(33.0, 0.0, 20.5)), scout), "S-05"
    )
    assert "SCOUT_02" in veto.reason


def test_s05_vertical_separation_alone_is_enough() -> None:
    harness = Harness()
    scout = harness.add(_snapshot("SCOUT_01", pos_enu=Vec3(e=0.0, n=0.0, u=20.0)))
    harness.add(_snapshot("SCOUT_02", pos_enu=Vec3(e=30.0, n=0.0, u=20.0)))
    assert isinstance(
        harness.gate.check(_command(target_enu=(33.0, 0.0, 40.0)), scout), Allow
    )


def test_s05_holds_the_lower_priority_drone_only() -> None:
    rule = SeparationRule(min_horizontal_m=10.0, min_vertical_m=5.0)
    rescue = _snapshot(
        "RESCUE_01",
        role=DroneRole.ROLE_RESCUE,
        capabilities=_rescue_capabilities(),
        pos_enu=Vec3(e=0.0, n=0.0, u=10.0),
    )
    scout = _snapshot("SCOUT_01", pos_enu=Vec3(e=3.0, n=0.0, u=10.5))
    conflicting = [rescue, scout]

    actions = rule.evaluate(_world(now=1.0, drones=conflicting))
    assert [(action.drone_id, action.action) for action in actions] == [
        ("SCOUT_01", SafetyResponse.HOLD)
    ]

    assert rule.evaluate(_world(now=2.0, drones=conflicting)) == []

    separated = [
        rescue,
        _snapshot("SCOUT_01", pos_enu=Vec3(e=300.0, n=0.0, u=10.5)),
    ]
    assert rule.evaluate(_world(now=3.0, drones=separated)) == []
    assert rule.evaluate(_world(now=4.0, drones=conflicting))[0].drone_id == "SCOUT_01"


# ---------------------------------------------------------------------------
# S-06 — signed approval for irreversible actions
# ---------------------------------------------------------------------------
def _drop_command(harness: Harness, **overrides: Any) -> FlightCommand:
    defaults: dict[str, Any] = {
        "command_id": "drop-0001",
        "drone_id": "RESCUE_01",
        "target_enu": (200.0, 100.0, 8.0),
        "target_confirmed_ts_mono": harness.now,
        "target_sigma_m": 1.0,
    }
    defaults.update(overrides)
    return _command("release_payload", **defaults)


def test_s06_gate_vetoes_an_irreversible_action_without_a_token() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    veto = _expect_veto(harness.gate.check(_drop_command(harness), rescue), "S-06")
    assert "needs an approval token" in veto.reason


def test_s06_valid_token_allows_the_drop() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    command = _drop_command(harness)
    token = harness.issue_drop_token(command)
    signed = _drop_command(harness, approval_token=token)
    assert isinstance(harness.gate.check(signed, rescue), Allow)


def test_s06_token_is_bound_to_one_command() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    token = harness.issue_drop_token(_drop_command(harness))
    replay = _drop_command(harness, command_id="drop-0002", approval_token=token)
    veto = _expect_veto(harness.gate.check(replay, rescue), "S-06")
    assert "another command" in veto.reason


def test_s06_expired_token_is_rejected() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    command = _drop_command(harness)
    token = harness.issue_drop_token(command)

    harness.now = 61.0
    late = _drop_command(
        harness,
        issued_ts_mono=61.0,
        target_confirmed_ts_mono=61.0,
        approval_token=token,
    )
    veto = _expect_veto(harness.gate.check(late, rescue), "S-06")
    assert "expired" in veto.reason


def test_s06_tampered_token_is_rejected() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    command = _drop_command(harness)
    token = harness.issue_drop_token(command)
    payload, signature = token.split(".", 1)
    flipped = "A" if signature[-1] != "A" else "B"
    tampered = f"{payload}.{signature[:-1]}{flipped}"

    veto = _expect_veto(
        harness.gate.check(
            _drop_command(harness, approval_token=tampered), rescue
        ),
        "S-06",
    )
    assert "token" in veto.reason


# ---------------------------------------------------------------------------
# S-07 — speed limits
# ---------------------------------------------------------------------------
def test_s07_gate_vetoes_speed_above_the_declared_maximum() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    veto = _expect_veto(harness.gate.check(_command(speed_ms=20.0), drone), "S-07")
    assert "max_speed_ms" in veto.reason


def test_s07_gate_vetoes_a_non_positive_speed() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    veto = _expect_veto(harness.gate.check(_command(speed_ms=0.0), drone), "S-07")
    assert "positive" in veto.reason


def test_s07_gate_allows_speed_within_the_envelope() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    assert isinstance(harness.gate.check(_command(speed_ms=8.0), drone), Allow)


# ---------------------------------------------------------------------------
# S-08 — target confirmation freshness before a drop
# ---------------------------------------------------------------------------
def test_s08_gate_vetoes_a_stale_target_confirmation() -> None:
    harness = Harness(now=10.0)
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
            last_heartbeat_mono=10.0,
        )
    )
    command = _drop_command(
        harness,
        issued_ts_mono=10.0,
        target_confirmed_ts_mono=0.0,
    )
    token = harness.issue_drop_token(command)
    signed = _drop_command(
        harness,
        issued_ts_mono=10.0,
        target_confirmed_ts_mono=0.0,
        approval_token=token,
    )
    veto = _expect_veto(harness.gate.check(signed, rescue), "S-08")
    assert "old" in veto.reason


def test_s08_gate_vetoes_a_target_with_too_much_uncertainty() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    command = _drop_command(harness, target_sigma_m=5.0)
    token = harness.issue_drop_token(command)
    signed = _drop_command(harness, target_sigma_m=5.0, approval_token=token)
    veto = _expect_veto(harness.gate.check(signed, rescue), "S-08")
    assert "uncertainty" in veto.reason


def test_s08_gate_vetoes_a_drop_without_confirmation() -> None:
    harness = Harness()
    rescue = harness.add(
        _snapshot(
            "RESCUE_01",
            role=DroneRole.ROLE_RESCUE,
            capabilities=_rescue_capabilities(),
        )
    )
    command = _drop_command(harness, target_confirmed_ts_mono=None)
    token = harness.issue_drop_token(command)
    signed = _drop_command(
        harness,
        target_confirmed_ts_mono=None,
        approval_token=token,
    )
    veto = _expect_veto(harness.gate.check(signed, rescue), "S-08")
    assert "no target confirmation" in veto.reason


# ---------------------------------------------------------------------------
# S-09 — weather
# ---------------------------------------------------------------------------
def test_s09_gate_blocks_takeoff_in_high_wind() -> None:
    harness = Harness()
    harness.weather = WeatherView(wind_ms=15.0, visibility_m=2000.0)
    drone = harness.add(_snapshot())
    veto = _expect_veto(
        harness.gate.check(
            _command(action="takeoff", target_enu=None, altitude_m=20.0), drone
        ),
        "S-09",
    )
    assert "wind" in veto.reason


def test_s09_gate_blocks_transit_in_low_visibility() -> None:
    harness = Harness()
    harness.weather = WeatherView(wind_ms=2.0, visibility_m=100.0)
    drone = harness.add(_snapshot())
    veto = _expect_veto(harness.gate.check(_command(), drone), "S-09")
    assert "visibility" in veto.reason


def test_s09_holds_a_towing_drone_when_the_weather_turns() -> None:
    rule = WeatherRule(max_wind_ms=10.0, min_visibility_m=500.0)
    towing = _snapshot(
        "RESCUE_01",
        role=DroneRole.ROLE_RESCUE,
        capabilities=_rescue_capabilities(),
        state="TOWING",
    )
    storm = WeatherView(wind_ms=18.0, visibility_m=800.0)

    actions = rule.evaluate(_world(now=1.0, drones=[towing], weather=storm))
    assert [(action.rule, action.action) for action in actions] == [
        ("S-09", SafetyResponse.HOLD)
    ]
    assert rule.evaluate(_world(now=2.0, drones=[towing], weather=storm)) == []
    calm = WeatherView(wind_ms=3.0, visibility_m=3000.0)
    assert rule.evaluate(_world(now=3.0, drones=[towing], weather=calm)) == []


# ---------------------------------------------------------------------------
# S-10 — capability match
# ---------------------------------------------------------------------------
def test_s10_gate_vetoes_a_command_the_platform_never_declared() -> None:
    harness = Harness()
    indoor = harness.add(
        _snapshot(
            "ESP32_01",
            role=DroneRole.ROLE_SCOUT_INDOOR,
            capabilities=_indoor_capabilities(),
            pos_enu=Vec3(e=0.0, n=0.0, u=1.0),
        )
    )
    veto = _expect_veto(
        harness.gate.check(
            _command(drone_id="ESP32_01", target_enu=(0.0, 0.0, 1.0)), indoor
        ),
        "S-10",
    )
    assert "goto_local" in veto.reason


def test_s10_gate_vetoes_a_payload_drop_without_the_hardware() -> None:
    harness = Harness()
    scout = harness.add(_snapshot())
    command = _drop_command(harness, drone_id="SCOUT_01", target_enu=(200.0, 100.0, 8.0))
    token = harness.issue_drop_token(command)
    signed = _drop_command(
        harness,
        drone_id="SCOUT_01",
        target_enu=(200.0, 100.0, 8.0),
        approval_token=token,
    )
    veto = _expect_veto(harness.gate.check(signed, scout), "S-10")
    assert "not installed" in veto.reason


def test_s10_gate_vetoes_an_unknown_action() -> None:
    harness = Harness()
    drone = harness.add(_snapshot())
    veto = _expect_veto(
        harness.gate.check(_command(action="fly_to_moon"), drone), "S-10"
    )
    assert "unknown command" in veto.reason


def test_s10_gate_accepts_a_declared_indoor_attitude_command() -> None:
    harness = Harness()
    indoor = harness.add(
        _snapshot(
            "ESP32_01",
            role=DroneRole.ROLE_SCOUT_INDOOR,
            capabilities=_indoor_capabilities(),
            pos_enu=Vec3(e=0.0, n=0.0, u=1.0),
        )
    )
    decision = harness.gate.check(
        _command(
            "set_attitude_target",
            drone_id="ESP32_01",
            target_enu=None,
        ),
        indoor,
    )
    assert isinstance(decision, Allow)


# ---------------------------------------------------------------------------
# S-11 — kill bypass
# ---------------------------------------------------------------------------
def test_s11_kill_bypasses_every_other_rule() -> None:
    harness = Harness(now=100.0)
    harness.heartbeat = 0.0  # watchdog tripped
    drone = harness.add(
        _snapshot(
            battery_pct=1.0,
            pos_enu=Vec3(e=5000.0, n=0.0, u=500.0),
            last_heartbeat_mono=0.0,
        )
    )
    stale = _command(
        action="kill",
        issued_ts_mono=0.0,
        ttl_s=0.001,
        target_enu=(5000.0, 0.0, 500.0),
    )
    decision = harness.gate.check(stale, drone)
    assert isinstance(decision, Allow)
    assert decision.rule == KillRule.id == "S-11"
    assert harness.vetoes == []


# ---------------------------------------------------------------------------
# S-12 — orchestrator watchdog
# ---------------------------------------------------------------------------
def test_s12_watchdog_vetoes_commands_when_the_orchestrator_stops() -> None:
    harness = Harness(now=5.0)
    harness.heartbeat = 0.0
    drone = harness.add(_snapshot(last_heartbeat_mono=5.0))
    veto = _expect_veto(
        harness.gate.check(_command(issued_ts_mono=5.0), drone), "S-12"
    )
    assert "watchdog" in veto.reason


def test_s12_watchdog_is_disarmed_until_the_first_heartbeat() -> None:
    harness = Harness(now=100.0)
    harness.heartbeat = None
    drone = harness.add(_snapshot(last_heartbeat_mono=100.0))
    assert isinstance(
        harness.gate.check(_command(issued_ts_mono=100.0), drone), Allow
    )


def test_s12_watchdog_recovers_the_fleet_locally() -> None:
    rule = WatchdogRule(timeout_s=3.0)
    scout = _snapshot("SCOUT_01")
    indoor = _snapshot(
        "ESP32_01",
        role=DroneRole.ROLE_SCOUT_INDOOR,
        capabilities=_indoor_capabilities(),
        pos_enu=Vec3(e=0.0, n=0.0, u=1.0),
    )
    world = _world(now=5.0, drones=[scout, indoor], heartbeat=0.0)

    actions = rule.evaluate(world)
    assert [(action.drone_id, action.action) for action in actions] == [
        ("SCOUT_01", SafetyResponse.RTL),
        ("ESP32_01", SafetyResponse.LAND),
    ]
    assert rule.evaluate(world) == []


# ---------------------------------------------------------------------------
# Limits and the independent 5 Hz loop
# ---------------------------------------------------------------------------
def test_limits_are_read_from_system_settings() -> None:
    limits = SafetyLimits.from_settings()
    assert limits.tick_hz == pytest.approx(5.0)
    assert limits.link_hold_s == pytest.approx(2.0)
    assert limits.link_rtl_s == pytest.approx(10.0)
    assert limits.batt_reserve_pct == pytest.approx(20.0)


async def test_supervisor_loop_publishes_safety_actions() -> None:
    clock = SimClock(time_scale=1.0)
    bus = InProcBus()
    supervisor = SafetySupervisor(
        clock=clock,
        bus=bus,
        geofence=GEOFENCE,
        mission_id="M-SAFE-1",
    )
    supervisor.register_drone(_snapshot("SCOUT_01", battery_pct=24.0))
    supervisor.register_drone(_snapshot("SCOUT_02", battery_pct=5.0))

    received: list[Envelope] = []
    done = asyncio.Event()

    async def handler(event: Envelope) -> None:
        received.append(event)
        if len(received) == 2:
            done.set()

    subscription = bus.subscribe("*", handler)
    await supervisor.start()
    try:
        await asyncio.wait_for(done.wait(), timeout=5.0)
    finally:
        await supervisor.stop()
        await subscription.close()
        await bus.close()

    actions = {
        event.payload["drone_id"]: event.payload["action"] for event in received
    }
    assert actions == {"SCOUT_01": "RTL", "SCOUT_02": "LAND"}
    assert all(event.type is EventType.SAFETY_ACTION for event in received)
    assert all(event.payload["rule"] == "S-02" for event in received)
    assert all(event.mission_id == "M-SAFE-1" for event in received)
    # First tick is one 0.2 s period after start: exactly 5 Hz.
    assert all(event.ts_mono >= 0.2 for event in received)


async def test_supervisor_publishes_vetoes_from_the_gate() -> None:
    clock = SimClock(time_scale=1.0)
    bus = InProcBus()
    supervisor = SafetySupervisor(
        clock=clock,
        bus=bus,
        geofence=GEOFENCE,
        mission_id="M-SAFE-1",
    )
    drone = _snapshot(battery_pct=5.0)
    supervisor.register_drone(drone)

    decision = supervisor.gate.check(
        _command(action="takeoff", target_enu=None, altitude_m=20.0), drone
    )
    assert isinstance(decision, Veto)
    assert decision.rule == "S-02"

    received: list[Envelope] = []
    done = asyncio.Event()

    async def handler(event: Envelope) -> None:
        received.append(event)
        if len(received) == 2:
            done.set()

    subscription = bus.subscribe("*", handler)
    try:
        actions = await supervisor.tick()
        assert [action.action for action in actions] == [SafetyResponse.LAND]
        await asyncio.wait_for(done.wait(), timeout=5.0)
    finally:
        await subscription.close()
        await bus.close()

    vetoes = [event for event in received if event.type is EventType.SAFETY_VETO]
    safety_actions = [
        event for event in received if event.type is EventType.SAFETY_ACTION
    ]
    assert len(vetoes) == 1
    assert vetoes[0].payload["rule"] == "S-02"
    assert vetoes[0].payload["command_id"] == "cmd-0001"
    assert vetoes[0].payload["drone_id"] == "SCOUT_01"
    assert len(safety_actions) == 1
    assert safety_actions[0].payload["action"] == "LAND"
