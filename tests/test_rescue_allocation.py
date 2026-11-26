"""Task 3.4 — shoreline selection, rescue feasibility and allocation.

The tests pin the mathematics of §6.3-§6.5:

- candidates come only from points marked ``access: true``;
- ``J(S) = d(T,S)/v_tow + beta·d(S,base)/v_team``;
- obstacle-crossing and out-of-geofence paths are refused with a reason;
- the four rescue phases and the ``E_need``/margin arithmetic are explicit;
- the allocator uses the Hungarian matrix and never drops an incident
  silently: a refusal becomes a ground-team dispatch with the reason.
"""

from __future__ import annotations

import math

import pytest
from shapely.geometry import Polygon

from aegis.contracts import Capabilities, EnergySpec, PositionSource
from aegis.core import AccessPoint, ShorelineConfig, load_geofence, load_shoreline
from aegis.planning import (
    AllocatorConfig,
    DriftTracker,
    Incident,
    RescueConfig,
    RescueUnit,
    allocate,
    choose_shore_point,
    evaluate_rescue,
    ground_team_event_payload,
    sample_shoreline,
    shore_candidates,
)

RESCUE_ENERGY = EnergySpec(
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

SUPPORTS = frozenset(
    {
        "arm",
        "takeoff",
        "goto_local",
        "rtl",
        "land",
        "kill",
        "release_payload",
        "start_tow",
        "stop_tow",
    }
)


def rescue_capabilities(
    *,
    payload_drop: bool = True,
    tow_hook: bool = True,
    energy: EnergySpec | None = RESCUE_ENERGY,
) -> Capabilities:
    """Rescue capability set matching ``config/capabilities/sim_rescue_v1.yaml``."""
    return Capabilities(
        position_source=PositionSource.SIM_TRUTH,
        has_gps=True,
        has_baro=True,
        has_optical_flow=False,
        has_tof=False,
        has_imu=True,
        camera=None,
        has_payload_drop=payload_drop,
        has_tow_hook=tow_hook,
        supports=SUPPORTS,
        max_speed_ms=10.0,
        energy=energy,
    )


def rescue_unit(
    drone_id: str = "RESCUE_01",
    *,
    home: tuple[float, float] = (-20.0, 0.0),
    battery: float = 100.0,
    state: str = "ARMED",
    capabilities: Capabilities | None = None,
) -> RescueUnit:
    return RescueUnit(
        drone_id=drone_id,
        home_enu=home,
        battery_pct=battery,
        capabilities=rescue_capabilities() if capabilities is None else capabilities,
        state=state,
    )


@pytest.fixture(scope="module")
def shoreline() -> ShorelineConfig:
    return load_shoreline("config/shoreline.yaml")


@pytest.fixture(scope="module")
def geofence():  # type: ignore[no-untyped-def]
    return load_geofence("config/geofence.yaml")


# ----------------------------------------------------------------------
# Shore candidates and J(S)
# ----------------------------------------------------------------------
def test_sample_shoreline_spacing_and_endpoints() -> None:
    samples = sample_shoreline([(0.0, 0.0), (30.0, 0.0)], spacing_m=10.0)
    assert [sample.enu for sample in samples] == [
        (0.0, 0.0),
        (10.0, 0.0),
        (20.0, 0.0),
        (30.0, 0.0),
    ]
    assert [sample.along_m for sample in samples] == [0.0, 10.0, 20.0, 30.0]


def test_shore_candidates_filter_access_true(shoreline: ShorelineConfig) -> None:
    candidates = shore_candidates(shoreline)
    ids = [candidate.access_id for candidate in candidates]
    assert ids == ["ACCESS_ALPHA", "ACCESS_BRAVO"]
    assert "ACCESS_CHARLIE" not in ids


def test_choose_shore_prefers_nearest_accessible(shoreline: ShorelineConfig) -> None:
    choice = choose_shore_point(
        (300.0, 200.0),
        shoreline,
        (0.0, 0.0),
        v_tow_ms=2.0,
        v_team_ms=8.0,
        beta=0.5,
    )
    assert choice.feasible
    assert choice.access_id == "ACCESS_BRAVO"
    assert choice.point == (300.0, 195.0)
    expected_cost = 5.0 / 2.0 + 0.5 * math.dist((300.0, 195.0), (0.0, 0.0)) / 8.0
    assert choice.cost_s == pytest.approx(expected_cost)


def test_choose_shore_rejects_obstacle_crossing(shoreline: ShorelineConfig) -> None:
    obstacle = Polygon([(45.0, 140.0), (75.0, 140.0), (75.0, 170.0), (45.0, 170.0)])
    choice = choose_shore_point(
        (60.0, 180.0),
        shoreline,
        (0.0, 0.0),
        obstacles=[obstacle],
    )
    assert choice.feasible
    assert choice.access_id == "ACCESS_BRAVO"
    alpha = [item for item in choice.rejected if item.access_id == "ACCESS_ALPHA"]
    assert alpha and "obstacle" in alpha[0].reason


def test_choose_shore_rejects_outside_geofence(
    shoreline: ShorelineConfig,
    geofence,  # type: ignore[no-untyped-def]
) -> None:
    choice = choose_shore_point(
        (1000.0, 200.0),
        shoreline,
        (0.0, 0.0),
        geofence=geofence,
    )
    assert not choice.feasible
    assert choice.point is None
    assert all("geofence" in rejection.reason for rejection in choice.rejected)


def test_choose_shore_without_accessible_points() -> None:
    shoreline = ShorelineConfig(
        points_enu=[(0.0, 0.0), (100.0, 0.0)],
        access_points=[
            AccessPoint(id="CLIFF", enu=(50.0, 0.0), access=False, note="cliff"),
        ],
    )
    choice = choose_shore_point((50.0, 40.0), shoreline, (0.0, 0.0))
    assert not choice.feasible
    assert choice.reason == "no accessible shore point"


def test_choose_shore_geofence_contains_both_ends(
    shoreline: ShorelineConfig,
    geofence,  # type: ignore[no-untyped-def]
) -> None:
    choice = choose_shore_point(
        (300.0, 200.0),
        shoreline,
        (0.0, 0.0),
        geofence=geofence,
    )
    assert choice.feasible
    assert geofence.contains_horizontal(*choice.point)  # type: ignore[misc]


# ----------------------------------------------------------------------
# Drift tracker
# ----------------------------------------------------------------------
def test_drift_tracker_converges_to_constant_velocity() -> None:
    tracker = DriftTracker(
        initial_enu=(100.0, 100.0),
        initial_velocity_ms=(0.0, 0.0),
        accel_var_m2s4=0.05,
        measurement_var_m2=1.0,
    )
    velocity = (0.5, -0.2)
    for step in range(1, 41):
        truth = (100.0 + velocity[0] * 2.0 * step, 100.0 + velocity[1] * 2.0 * step)
        tracker.step(2.0, measurement_enu=truth, sigma_m=1.0)

    assert tracker.velocity_ms[0] == pytest.approx(0.5, abs=0.05)
    assert tracker.velocity_ms[1] == pytest.approx(-0.2, abs=0.05)
    assert math.dist(tracker.position_enu, (140.0, 84.0)) < 1.5

    predicted = tracker.predict(10.0)
    assert predicted[0] == pytest.approx(tracker.position_enu[0], abs=6.0)


# ----------------------------------------------------------------------
# Four-phase feasibility
# ----------------------------------------------------------------------
def test_feasibility_has_four_phases_and_expected_energy() -> None:
    unit = rescue_unit()
    result = evaluate_rescue(
        unit,
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
    )
    assert result.feasible
    assert [phase.name for phase in result.phases] == [
        "TRANSIT",
        "DROPPING",
        "TOWING",
        "RETURN",
    ]
    assert result.completion_s == pytest.approx(
        sum(phase.duration_s for phase in result.phases)
    )
    assert result.energy_available_wh == pytest.approx(96.0)
    assert 0.0 < result.margin < 1.0
    assert result.thrust_n < result.thrust_limit_n
    assert result.thrust_limit_n == pytest.approx(28.0)

    transit, drop, tow, return_phase = result.phases
    expected = 1.3 * (
        transit.energy_wh + drop.energy_wh + tow.energy_wh + return_phase.energy_wh
    ) + 240.0 * 30.0 / 3600.0
    assert result.energy_need_wh == pytest.approx(expected)


def test_feasibility_projects_drifting_target() -> None:
    unit = rescue_unit()
    stationary = evaluate_rescue(
        unit,
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
    )
    drifting = evaluate_rescue(
        unit,
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
        drift_ms=(1.0, 0.5),
    )
    assert drifting.target_enu[0] > 300.0
    assert drifting.target_enu[1] > 200.0
    assert drifting.phases[0].distance_m > stationary.phases[0].distance_m


def test_low_battery_is_refused_with_reason() -> None:
    result = evaluate_rescue(
        rescue_unit(battery=25.0),
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
    )
    assert not result.feasible
    assert "battery" in result.reasons
    assert result.margin < 0.0


def test_wind_and_state_are_refused() -> None:
    windy = evaluate_rescue(
        rescue_unit(),
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
        wind_ms=12.0,
    )
    assert "wind" in windy.reasons

    idle = evaluate_rescue(
        rescue_unit(state="IDLE"),
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
    )
    assert "state" in idle.reasons


def test_scout_capabilities_are_refused() -> None:
    caps = rescue_capabilities(payload_drop=False, tow_hook=False)
    result = evaluate_rescue(
        rescue_unit(capabilities=caps),
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
    )
    assert "capabilities:payload_drop" in result.reasons
    assert "capabilities:tow_hook" in result.reasons


def test_thrust_constraint_is_refused() -> None:
    result = evaluate_rescue(
        rescue_unit(),
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
        config=RescueConfig(tow_speed_ms=6.0),
    )
    assert "thrust" in result.reasons


def test_missing_energy_model_is_refused() -> None:
    result = evaluate_rescue(
        rescue_unit(capabilities=rescue_capabilities(energy=None)),
        target_enu=(300.0, 200.0),
        shore_enu=(300.0, 195.0),
    )
    assert result.reasons == ("energy_model",)
    assert result.phases == ()


# ----------------------------------------------------------------------
# Allocator
# ----------------------------------------------------------------------
def test_allocator_prefers_the_nearer_unit(shoreline: ShorelineConfig) -> None:
    result = allocate(
        [Incident("INC-1", (300.0, 200.0))],
        [
            rescue_unit("RESCUE_FAR", home=(-200.0, 0.0)),
            rescue_unit("RESCUE_NEAR", home=(500.0, 0.0)),
        ],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
    )
    assert len(result.assignments) == 1
    assignment = result.assignments[0]
    assert assignment.drone_id == "RESCUE_NEAR"
    assert assignment.cost < 1.0
    assert assignment.margin > 0.0
    assert not result.ground_team_required


def test_allocator_assigns_distinct_units_to_two_incidents(
    shoreline: ShorelineConfig,
) -> None:
    result = allocate(
        [
            Incident("INC-WEST", (100.0, 180.0)),
            Incident("INC-EAST", (500.0, 220.0)),
        ],
        [
            rescue_unit("RESCUE_WEST", home=(0.0, 0.0)),
            rescue_unit("RESCUE_EAST", home=(600.0, 0.0)),
        ],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
    )
    assert len(result.assignments) == 2
    assert {item.drone_id for item in result.assignments} == {
        "RESCUE_WEST",
        "RESCUE_EAST",
    }
    assert {item.incident_id for item in result.assignments} == {
        "INC-WEST",
        "INC-EAST",
    }


def test_allocator_ground_team_dispatch_on_energy_deficit(
    shoreline: ShorelineConfig,
) -> None:
    result = allocate(
        [Incident("INC-1", (300.0, 200.0))],
        [
            rescue_unit("RESCUE_01", battery=28.0),
            rescue_unit("RESCUE_02", home=(500.0, 0.0), battery=28.0),
        ],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
    )
    assert not result.assignments
    assert len(result.unassigned) == 1
    assert "battery" in result.unassigned[0].reasons
    assert result.ground_team_required
    dispatch = result.ground_team_dispatches[0]
    assert dispatch.access_id == "ACCESS_BRAVO"
    assert "فريق بري" in dispatch.message_ar
    payload = ground_team_event_payload(dispatch)
    assert payload["incident_id"] == "INC-1"
    assert payload["access_id"] == "ACCESS_BRAVO"
    assert payload["shore_enu"] == [300.0, 195.0]


def test_allocator_orders_incidents_by_priority(shoreline: ShorelineConfig) -> None:
    result = allocate(
        [
            Incident("INC-LOW", (300.0, 200.0), confidence=0.5),
            Incident("INC-HIGH", (300.0, 200.0), confidence=0.99),
        ],
        [rescue_unit("RESCUE_01")],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
    )
    assert result.incident_ids[0] == "INC-HIGH"
    assert result.assignments[0].incident_id == "INC-HIGH"
    assert result.unassigned[0].incident_id == "INC-LOW"


def test_allocator_cost_formula(shoreline: ShorelineConfig) -> None:
    config = AllocatorConfig(eta_ref_s=100.0)
    result = allocate(
        [Incident("INC-1", (300.0, 200.0))],
        [rescue_unit("RESCUE_01")],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
        config=config,
    )
    assignment = result.assignments[0]
    feasibility = assignment.feasibility
    risk = math.dist(feasibility.target_enu, feasibility.shore_enu) / 500.0
    expected = (
        0.6 * feasibility.eta_s / 100.0
        + 0.3 * (1.0 - feasibility.margin)
        + 0.1 * risk
    )
    assert assignment.cost == pytest.approx(expected)


def test_allocator_without_units_dispatches_ground_team(
    shoreline: ShorelineConfig,
) -> None:
    result = allocate(
        [Incident("INC-1", (300.0, 200.0))],
        [],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
    )
    assert result.unassigned[0].reasons == ("no_units",)
    assert result.ground_team_required


def test_allocator_without_accessible_shore_dispatches_ground_team() -> None:
    shoreline = ShorelineConfig(
        points_enu=[(0.0, 0.0), (100.0, 0.0)],
        access_points=[
            AccessPoint(id="CLIFF", enu=(50.0, 0.0), access=False, note="cliff"),
        ],
    )
    result = allocate(
        [Incident("INC-1", (50.0, 40.0))],
        [rescue_unit("RESCUE_01")],
        shoreline=shoreline,
        ground_team_base_enu=(0.0, 0.0),
    )
    assert result.unassigned[0].reasons == ("shore",)
    dispatch = result.ground_team_dispatches[0]
    assert dispatch.shore_point is None
    assert "شاطئ" in dispatch.message_ar
