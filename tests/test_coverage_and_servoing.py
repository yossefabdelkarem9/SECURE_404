"""Task 3.3 — coverage planning and visual servoing (§6.2, §7.13).

Coverage is tested as a pipeline of pure functions: swath geometry, the
0…175° sweep search, Shapely boustrophedon, per-scout capacity, proportional
splitting, Hungarian assignment, the post-assignment energy check, altitude
layers and replanning after a scout is lost.  The headline assertion is that
the generated path covers **at least 95 %** of the polygon.

Servoing is tested in open loop (signs, limits, loss handling) and in a
closed Sim-Lite building orbit: one full lap must take
``2πR/v ± 10 %``, the radius error must stay below 10 % and the building
centre must stay within ±15 % of the image width.
"""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from shapely.geometry import Point, Polygon

from aegis.contracts import CameraSpec, EnergySpec, UnsupportedCapability
from aegis.planning import (
    CoverageConfig,
    ScoutCapacity,
    ScoutState,
    ServoConfig,
    ServoMode,
    VisualServo,
    assign_chunks,
    best_sweep_angle,
    chunk_footprint,
    coverage_ratio,
    lawnmower,
    path_length,
    plan_coverage,
    replan_after_loss,
    scout_capacities,
    split_path,
    swath_width,
    verify_assignment,
    vertical_layers,
)

CAMERA = CameraSpec(
    width=640,
    height=480,
    fps=30.0,
    hfov_deg=62.0,
    tilt_down_deg=90.0,
)
OBLIQUE = CameraSpec(
    width=640,
    height=480,
    fps=30.0,
    hfov_deg=62.0,
    tilt_down_deg=45.0,
)


def _energy(e_cap_wh: float = 16.0) -> EnergySpec:
    return EnergySpec(
        e_cap_wh=e_cap_wh,
        p_hover_w=120.0,
        p_cruise_w=100.0,
        v_cruise_ms=8.0,
        mass_empty_kg=1.5,
        thrust_max_n=40.0,
    )


def _scout(
    index: int,
    *,
    e_cap_wh: float = 16.0,
    home: tuple[float, float] = (0.0, 0.0),
) -> ScoutState:
    return ScoutState(
        drone_id=f"S{index}",
        home_enu=home,
        battery_pct=90.0,
        energy=_energy(e_cap_wh),
        max_speed_ms=8.0,
    )


def _config() -> CoverageConfig:
    return CoverageConfig(
        camera=CAMERA,
        altitude_m=30.0,
        overlap=0.2,
        speed_ms=8.0,
    )


# ======================================================================
# 1. Swath width
# ======================================================================
def test_nadir_swath_is_two_h_tan_half_hfov() -> None:
    expected = 2.0 * 30.0 * math.tan(math.radians(62.0) / 2.0)
    assert swath_width(30.0, CAMERA) == pytest.approx(expected, rel=1e-12)
    assert swath_width(30.0, CAMERA, overlap=0.2) == pytest.approx(
        0.8 * expected, rel=1e-12
    )


def test_oblique_swath_uses_projected_corners_and_is_wider() -> None:
    nadir = swath_width(30.0, CAMERA)
    oblique = swath_width(30.0, OBLIQUE)
    assert oblique > nadir
    assert oblique == pytest.approx(92.663, rel=1e-3)


@given(
    altitude=st.floats(5.0, 120.0),
    overlap=st.floats(0.0, 0.9),
)
@settings(max_examples=50, deadline=None)
def test_swath_scales_with_altitude_and_overlap(altitude: float, overlap: float) -> None:
    base = swath_width(altitude, CAMERA)
    assert swath_width(2.0 * altitude, CAMERA) == pytest.approx(2.0 * base, rel=1e-9)
    assert swath_width(altitude, CAMERA, overlap=overlap) == pytest.approx(
        (1.0 - overlap) * base, rel=1e-9
    )


# ======================================================================
# 2-3. Sweep angle and boustrophedon path
# ======================================================================
def test_sweep_angle_prefers_the_short_axis() -> None:
    polygon = Polygon([(0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0)])
    choice = best_sweep_angle(polygon, 20.0, step_deg=5.0)
    assert choice.angle_rad == pytest.approx(0.0)
    assert choice.line_count == 5
    assert choice.turns == 4
    assert choice.total_length_m == pytest.approx(1000.0)


def test_lawnmower_covers_the_polygon_and_stays_inside() -> None:
    polygon = Polygon([(0.0, 0.0), (200.0, 0.0), (200.0, 150.0), (0.0, 150.0)])
    swath = swath_width(30.0, CAMERA, overlap=0.2)
    path = lawnmower(polygon, swath, 0.0)
    assert path
    assert path_length(path) > 0.0
    assert coverage_ratio(polygon, path, swath) >= 0.95
    buffered = polygon.buffer(1e-6)
    assert all(buffered.covers(Point(point)) for point in path)


@given(
    width=st.floats(30.0, 150.0),
    height=st.floats(30.0, 150.0),
    swath=st.floats(5.0, 40.0),
)
@settings(max_examples=30, deadline=None)
def test_lawnmower_coverage_property(width: float, height: float, swath: float) -> None:
    polygon = Polygon([(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)])
    path = lawnmower(polygon, swath, 0.0)
    assert coverage_ratio(polygon, path, swath) >= 0.95
    buffered = polygon.buffer(1e-6)
    assert all(buffered.covers(Point(point)) for point in path)


# ======================================================================
# 4-5. Capacity, splitting and assignment
# ======================================================================
def test_split_path_is_contiguous_and_proportional() -> None:
    path = [(0.0, 0.0), (30.0, 0.0), (30.0, 40.0), (90.0, 40.0)]
    chunks = split_path(path, [1.0, 2.0, 3.0])
    assert [chunk.index for chunk in chunks] == [0, 1, 2]
    assert sum(chunk.length_m for chunk in chunks) == pytest.approx(path_length(path))
    assert chunks[0].start == pytest.approx(path[0])
    assert chunks[-1].end == pytest.approx(path[-1])
    for first, second in pairwise(chunks):
        assert first.end == pytest.approx(second.start)
    ratios = [chunk.length_m / chunks[0].length_m for chunk in chunks]
    assert ratios == pytest.approx([1.0, 2.0, 3.0], rel=1e-12)


@given(
    xs=st.lists(st.floats(1.0, 100.0), min_size=2, max_size=5),
    share_a=st.floats(0.1, 10.0),
    share_b=st.floats(0.1, 10.0),
)
@settings(max_examples=50, deadline=None)
def test_split_path_property(xs: list[float], share_a: float, share_b: float) -> None:
    path = [(0.0, 0.0)]
    for x in xs:
        path.append((path[-1][0] + x, 0.0))
    chunks = split_path(path, [share_a, share_b])
    assert sum(chunk.length_m for chunk in chunks) == pytest.approx(
        path_length(path), rel=1e-9
    )
    assert chunks[0].start == pytest.approx(path[0])
    assert chunks[0].end == pytest.approx(chunks[1].start)
    assert chunks[1].end == pytest.approx(path[-1])
    assert chunks[0].length_m / chunks[1].length_m == pytest.approx(
        share_a / share_b, rel=1e-9
    )


def _capacity(
    scout: ScoutState,
    *,
    available_wh: float = 50.0,
    usable_m: float = 10_000.0,
    speed_ms: float = 8.0,
) -> ScoutCapacity:
    return ScoutCapacity(
        scout=scout,
        available_wh=available_wh,
        transit_s=0.0,
        scan_s=3600.0,
        capacity_m=usable_m / 0.9,
        usable_m=usable_m,
        speed_ms=speed_ms,
    )


def test_assign_chunks_uses_the_hungarian_assignment() -> None:
    path = [(0.0, 0.0), (100.0, 0.0)]
    chunks = split_path(path, [1.0, 1.0])
    scouts = [
        _scout(0, home=(0.0, 0.0)),
        _scout(1, home=(100.0, 0.0)),
    ]
    capacities = [_capacity(scout) for scout in scouts]
    assignments = assign_chunks(
        chunks,
        capacities,
        _config(),
        Polygon([(0.0, -10.0), (100.0, -10.0), (100.0, 10.0), (0.0, 10.0)]),
        swath_m=10.0,
    )
    by_chunk = {assignment.chunk_index: assignment.drone_id for assignment in assignments}
    assert by_chunk == {0: "S0", 1: "S1"}
    assert all(assignment.feasible for assignment in assignments)


def test_verify_assignment_flags_an_energy_deficit() -> None:
    chunk = split_path([(0.0, 0.0), (1000.0, 0.0)], [1.0])[0]
    scout = _scout(0)
    capacity = _capacity(scout, available_wh=1.0)
    assignment = assign_chunks(
        [chunk],
        [capacity],
        _config(),
        Polygon([(0.0, -1.0), (1000.0, -1.0), (1000.0, 1.0), (0.0, 1.0)]),
        swath_m=10.0,
    )[0]
    verified = verify_assignment(assignment, capacity, _config())
    assert verified.feasible is False
    assert verified.reason == "battery"
    assert verified.margin < 0.0


def test_vertical_layers_separate_transit_altitudes() -> None:
    assert vertical_layers(3, 30.0) == pytest.approx((35.0, 38.0, 41.0))
    assert vertical_layers(0, 30.0) == ()


# ======================================================================
# 6-10. Full coverage plan, capacity growth and replanning
# ======================================================================
def test_plan_coverage_assigns_one_scout_when_capacity_allows() -> None:
    polygon = Polygon([(0.0, 0.0), (200.0, 0.0), (200.0, 150.0), (0.0, 150.0)])
    plan = plan_coverage(polygon, [_scout(0, e_cap_wh=20.0)], _config())
    assert plan.feasible is True
    assert plan.n == 1
    assert plan.reason is None
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.transit_altitude_m == pytest.approx(35.0)
    assert assignment.margin >= 0.0
    assert assignment.chunk.length_m > 0.0
    assert coverage_ratio(polygon, plan.path, plan.swath_m) >= 0.95


def test_plan_coverage_adds_scouts_for_a_large_area() -> None:
    polygon = Polygon([(0.0, 0.0), (300.0, 0.0), (300.0, 400.0), (0.0, 400.0)])
    scouts = [_scout(index) for index in range(4)]
    plan = plan_coverage(polygon, scouts, _config())
    assert plan.feasible is True
    assert plan.n == 3
    assert len(plan.assignments) == 3
    assert len({assignment.drone_id for assignment in plan.assignments}) == 3
    assert all(assignment.feasible for assignment in plan.assignments)
    assert coverage_ratio(polygon, plan.path, plan.swath_m) >= 0.95
    altitudes = sorted(assignment.transit_altitude_m for assignment in plan.assignments)
    assert altitudes == pytest.approx([35.0, 38.0, 41.0])


def test_plan_coverage_refuses_when_the_fleet_is_too_small() -> None:
    polygon = Polygon([(0.0, 0.0), (300.0, 0.0), (300.0, 300.0), (0.0, 300.0)])
    scouts = [_scout(index, e_cap_wh=1.0) for index in range(3)]
    plan = plan_coverage(polygon, scouts, _config())
    assert plan.feasible is False
    assert plan.assignments == ()
    assert plan.reason == "the area exceeds the current fleet capacity"
    assert plan.suggestions


def test_plan_coverage_refuses_without_scouts() -> None:
    polygon = Polygon([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)])
    plan = plan_coverage(polygon, [], _config())
    assert plan.feasible is False
    assert plan.reason == "no scouts available"
    assert plan.n == 0


def test_replan_after_loss_covers_the_uncovered_area() -> None:
    polygon = Polygon([(0.0, 0.0), (300.0, 0.0), (300.0, 300.0), (0.0, 300.0)])
    scouts = [_scout(index) for index in range(4)]
    config = _config()
    plan = plan_coverage(polygon, scouts, config)
    assert plan.feasible is True

    lost = plan.assignments[1]
    remaining = [scout for scout in scouts if scout.drone_id != lost.drone_id]
    new_plan = replan_after_loss(polygon, plan, remaining, lost.drone_id, config)
    assert new_plan.feasible is True
    assert lost.drone_id not in {assignment.drone_id for assignment in new_plan.assignments}

    uncovered = polygon.difference(chunk_footprint(lost.chunk.points, plan.swath_m))
    assert uncovered.area > 0.0
    assert coverage_ratio(uncovered, new_plan.path, new_plan.swath_m) >= 0.95


def test_scout_capacity_shrinks_with_distance_from_home() -> None:
    polygon = Polygon([(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)])
    near = _scout(0, home=(0.0, 0.0))
    far = _scout(1, home=(1000.0, 1000.0))
    capacities = scout_capacities([near, far], polygon, _config())
    assert capacities[0].usable_m > capacities[1].usable_m
    assert capacities[1].transit_s > capacities[0].transit_s


# ======================================================================
# Visual servoing — open loop
# ======================================================================
def _servo_config(*, h_ref_px: float = 336.0) -> ServoConfig:
    return ServoConfig(
        fx_px=420.0,
        u0_px=320.0,
        h_ref_px=h_ref_px,
        kp_u=0.8,
        kp_r=1.0,
        v_orbit_ms=1.5,
        building_height_m=20.0,
        nominal_radius_m=25.0,
        max_vx_ms=2.0,
        max_vy_ms=2.0,
        max_yaw_rate_rps=0.8,
        filter_alpha=1.0,
        loss_timeout_s=1.0,
        search_yaw_rate_rps=0.25,
        centered_tolerance_px=96.0,
    )


def test_esp32_servo_rejects_orbiting() -> None:
    with pytest.raises(UnsupportedCapability) as excinfo:
        VisualServo(
            _servo_config(),
            drone_id="ESP32_01",
            mode=ServoMode.ORBITING,
            supports_velocity_body=False,
        )
    assert excinfo.value.drone_id == "ESP32_01"
    assert excinfo.value.capability == "velocity_body"


def test_visual_centering_only_yaws_toward_the_target() -> None:
    servo = VisualServo(
        _servo_config(),
        drone_id="ESP32_01",
        mode=ServoMode.VISUAL_CENTERING,
        supports_velocity_body=False,
    )
    right = servo.update(u_px=450.0, h_bbox_px=300.0, ts=0.0)
    assert right.vx_ms == 0.0 and right.vy_ms == 0.0
    assert right.yaw_rate_rps < 0.0
    assert right.centered is False

    left = servo.update(u_px=240.0, h_bbox_px=300.0, ts=0.1)
    assert left.yaw_rate_rps > 0.0

    centred = servo.update(u_px=320.0, h_bbox_px=300.0, ts=0.2)
    assert centred.yaw_rate_rps == pytest.approx(0.0)
    assert centred.centered is True


def test_orbit_command_is_ccw_and_range_corrects_forward() -> None:
    servo = VisualServo(_servo_config(), drone_id="SCOUT_01", mode=ServoMode.ORBITING)
    command = servo.update(u_px=320.0, h_bbox_px=336.0, ts=0.0)
    assert command.mode is ServoMode.ORBITING
    assert command.vy_ms == pytest.approx(-1.5)
    assert command.vx_ms == pytest.approx(0.0, abs=1e-9)
    assert command.yaw_rate_rps == pytest.approx(1.5 / 25.0)
    assert command.range_est_m == pytest.approx(25.0)
    assert command.centered is True

    # A box larger than the reference means "too close": back off (vx < 0).
    closer = servo.update(u_px=320.0, h_bbox_px=420.0, ts=0.1)
    assert closer.vx_ms < 0.0
    assert closer.range_est_m < 25.0


def test_servo_hovers_then_searches_after_target_loss() -> None:
    servo = VisualServo(_servo_config(), drone_id="SCOUT_01", mode=ServoMode.ORBITING)
    servo.update(u_px=320.0, h_bbox_px=336.0, ts=0.0)
    hover = servo.update(u_px=None, h_bbox_px=None, ts=0.5, visible=False)
    assert hover.mode is ServoMode.HOVER
    assert hover.visible is False
    assert hover.yaw_rate_rps == 0.0
    assert (hover.vx_ms, hover.vy_ms, hover.vz_ms) == (0.0, 0.0, 0.0)

    search = servo.update(u_px=None, h_bbox_px=None, ts=2.0, visible=False)
    assert search.mode is ServoMode.SEARCH
    assert search.yaw_rate_rps == pytest.approx(0.25)


def test_servo_filter_smooths_the_box_height() -> None:
    config = replace(_servo_config(), filter_alpha=0.25)
    servo = VisualServo(config, drone_id="SCOUT_01", mode=ServoMode.ORBITING)
    first = servo.update(u_px=320.0, h_bbox_px=100.0, ts=0.0)
    second = servo.update(u_px=320.0, h_bbox_px=200.0, ts=0.1)
    assert first.h_bbox_px == pytest.approx(100.0)
    assert second.h_bbox_px == pytest.approx(125.0)


# ======================================================================
# Visual servoing — closed loops
# ======================================================================
def test_esp32_centering_closes_the_loop_within_15_percent_of_width() -> None:
    servo = VisualServo(
        _servo_config(),
        drone_id="ESP32_01",
        mode=ServoMode.VISUAL_CENTERING,
        supports_velocity_body=False,
    )
    target = (0.0, 50.0)  # north of the drone
    yaw = 1.2
    dt = 0.05
    for step in range(200):
        bearing = math.atan2(target[1], target[0])
        delta = (bearing - yaw + math.pi) % (2.0 * math.pi) - math.pi
        u_px = 320.0 - 420.0 * math.tan(delta)
        command = servo.update(u_px=u_px, h_bbox_px=300.0, ts=step * dt)
        yaw += command.yaw_rate_rps * dt

    bearing = math.atan2(target[1], target[0])
    delta = (bearing - yaw + math.pi) % (2.0 * math.pi) - math.pi
    final_u = 320.0 - 420.0 * math.tan(delta)
    assert abs(final_u - 320.0) <= 0.15 * 640.0


def test_closed_loop_building_orbit_matches_the_ideal_period() -> None:
    config = _servo_config()
    servo = VisualServo(config, drone_id="SCOUT_01", mode=ServoMode.ORBITING)
    radius = config.nominal_radius_m
    speed = config.v_orbit_ms
    expected_period = 2.0 * math.pi * radius / speed

    position = [radius, 0.0]
    yaw = math.pi + 0.08
    dt = 0.05
    elapsed = 0.0
    unwrapped = 0.0
    previous = 0.0
    max_radius_error = 0.0
    max_center_error_px = 0.0
    period: float | None = None
    start = tuple(position)

    for _ in range(5000):
        east, north = position
        bearing = math.atan2(-north, -east)  # building at the origin
        delta = (bearing - yaw + math.pi) % (2.0 * math.pi) - math.pi
        distance = math.hypot(east, north)
        u_px = config.u0_px - config.fx_px * math.tan(delta)
        h_px = config.fx_px * config.building_height_m / distance
        command = servo.update(u_px=u_px, h_bbox_px=h_px, ts=elapsed)

        yaw += command.yaw_rate_rps * dt
        forward = (math.cos(yaw), math.sin(yaw))
        left = (-math.sin(yaw), math.cos(yaw))
        position[0] += (command.vx_ms * forward[0] + command.vy_ms * left[0]) * dt
        position[1] += (command.vx_ms * forward[1] + command.vy_ms * left[1]) * dt
        elapsed += dt

        current = math.atan2(position[1], position[0])
        step_angle = (current - previous + math.pi) % (2.0 * math.pi) - math.pi
        unwrapped += step_angle
        previous = current

        max_radius_error = max(
            max_radius_error, abs(math.hypot(*position) - radius) / radius
        )
        max_center_error_px = max(max_center_error_px, abs(u_px - config.u0_px))
        if unwrapped >= 2.0 * math.pi and period is None:
            period = elapsed
            break

    assert period is not None
    assert abs(period - expected_period) / expected_period <= 0.10
    assert max_radius_error <= 0.10
    assert max_center_error_px <= 0.15 * CAMERA.width
    assert math.dist(tuple(position), start) <= 0.10 * radius
