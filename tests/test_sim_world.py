"""Task 2.4 — Sim-Lite world: energy, drifting victim, faults and towing (§7.8).

Four independent pieces are covered here:

- :class:`~aegis.planning.EnergyModel` — capacity, power curve, drain and
  return energy (§6.1);
- :class:`~aegis.adapters.DriftingVictim` — the three honest victim states,
  current drift, stamina and flotation probability;
- :class:`~aegis.adapters.FaultInjector` — scheduled link loss, battery leak,
  gust and frame loss, evaluated at a virtual instant;
- :class:`~aegis.adapters.SimLiteAdapter` — tow drag/speed cap, battery drain
  from the energy model, and the injected faults wired into the vehicle.

Everything runs on :class:`~aegis.core.SimClock`, so the numbers are exact and
the tests are fast.
"""

from __future__ import annotations

import math

import pytest

from aegis.adapters import (
    DriftingVictim,
    Fault,
    FaultInjector,
    FaultKind,
    SimLiteAdapter,
    VictimState,
)
from aegis.contracts import AckStatus, EnergySpec
from aegis.core import InProcBus, SimClock
from aegis.planning import EnergyModel

DRONE_ID = "RESCUE_01"


def _spec(**overrides: float) -> EnergySpec:
    base: dict[str, float] = {
        "e_cap_wh": 100.0,
        "soh": 0.9,
        "p_hover_w": 200.0,
        "p_cruise_w": 240.0,
        "v_cruise_ms": 10.0,
        "mass_empty_kg": 1.5,
        "mass_payload_kg": 0.5,
        "thrust_max_n": 30.0,
        "eta_prop": 0.6,
    }
    base.update(overrides)
    return EnergySpec(**base)


# ======================================================================
# EnergyModel (§6.1)
# ======================================================================
def test_energy_capacity_and_reserve() -> None:
    model = EnergyModel(_spec())
    assert model.capacity_wh == pytest.approx(90.0)  # 100 Wh * 0.9 SoH
    assert model.mass_kg == pytest.approx(2.0)
    assert model.available_wh(100.0, reserve_pct=20.0) == pytest.approx(72.0)
    assert model.available_wh(15.0, reserve_pct=20.0) == 0.0


def test_energy_power_curve_interpolates_between_hover_and_cruise() -> None:
    model = EnergyModel(_spec())
    assert model.power_w(speed_ms=0.0) == pytest.approx(200.0)
    assert model.power_w(speed_ms=10.0) == pytest.approx(240.0)
    assert model.power_w(speed_ms=5.0) == pytest.approx(220.0)
    # Above the measured cruise speed the blend saturates.
    assert model.power_w(speed_ms=20.0) == pytest.approx(240.0)


def test_energy_extra_drag_costs_f_over_eta() -> None:
    model = EnergyModel(_spec())
    base = model.power_w(speed_ms=5.0)
    loaded = model.power_w(speed_ms=5.0, extra_drag_n=3.0)
    assert loaded - base == pytest.approx(3.0 * 5.0 / 0.6)


def test_energy_drain_scales_with_time_and_speed() -> None:
    model = EnergyModel(_spec())
    hover_one_second = model.drain_pct(dt_s=1.0, speed_ms=0.0)
    assert hover_one_second == pytest.approx(200.0 / 3600.0 / 90.0 * 100.0)
    assert model.drain_pct(dt_s=0.0, speed_ms=0.0) == 0.0
    assert model.drain_pct(dt_s=2.0, speed_ms=0.0) == pytest.approx(
        2.0 * hover_one_second
    )
    assert model.drain_pct(dt_s=1.0, speed_ms=10.0) > hover_one_second


def test_energy_endurance_and_return_energy() -> None:
    model = EnergyModel(_spec())
    assert model.endurance_s(100.0) > model.endurance_s(30.0)
    assert model.return_energy_wh(0.0) == 0.0
    assert model.return_energy_wh(100.0) == pytest.approx(
        240.0 * (100.0 / 10.0) / 3600.0
    )
    assert model.return_energy_wh(200.0) == pytest.approx(2 * model.return_energy_wh(100.0))


def test_energy_momentum_estimate_is_positive_and_ordered() -> None:
    model = EnergyModel(_spec())
    hover = model.hover_power_estimate_w()
    assert hover > 0.0
    assert model.cruise_power_estimate_w() == pytest.approx(1.2 * hover)
    # Heavier payload → more hover power.
    assert model.hover_power_estimate_w(mass_kg=3.0) > hover


def test_energy_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        EnergyModel(_spec(), rotor_area_m2=0.0)
    with pytest.raises(ValueError):
        EnergyModel(_spec(), eta_hover=1.5)
    with pytest.raises(ValueError):
        EnergyModel(_spec(), k_cruise=0.0)
    model = EnergyModel(_spec())
    with pytest.raises(ValueError):
        model.hover_power_estimate_w(mass_kg=0.0)
    with pytest.raises(ValueError):
        model.power_w(speed_ms=1.0, extra_drag_n=-1.0)
    with pytest.raises(ValueError):
        model.drain_pct(dt_s=-1.0, speed_ms=0.0)
    with pytest.raises(ValueError):
        model.return_energy_wh(-1.0)


# ======================================================================
# DriftingVictim (§7.8)
# ======================================================================
def test_victim_drifts_with_the_current() -> None:
    victim = DriftingVictim(
        victim_id="V1",
        pos_enu=(0.0, 0.0),
        current_ms=(0.3, 0.1),
        walk_sigma_m=0.0,
        stamina_s=60.0,
    )
    victim.step(10.0)
    assert victim.pos_enu == pytest.approx((3.0, 1.0))
    assert victim.state is VictimState.STRUGGLING


def test_victim_exhausts_stamina_and_swims() -> None:
    victim = DriftingVictim(
        victim_id="V1", pos_enu=(0.0, 0.0), stamina_s=5.0, walk_sigma_m=0.0
    )
    victim.step(4.9)
    assert victim.state is VictimState.STRUGGLING
    victim.step(0.2)
    assert victim.state is VictimState.SWIMMING


def test_flotation_halves_the_drift() -> None:
    victim = DriftingVictim(
        victim_id="V1",
        pos_enu=(0.0, 0.0),
        current_ms=(0.4, 0.2),
        walk_sigma_m=0.0,
    )
    victim.state = VictimState.HOLDING_FLOTATION
    assert victim.drift_scale == 0.5
    victim.step(10.0)
    assert victim.pos_enu == pytest.approx((2.0, 1.0))


def test_flotation_probability_falls_with_distance() -> None:
    victim = DriftingVictim(
        victim_id="V1",
        pos_enu=(0.0, 0.0),
        flotation_radius_m=10.0,
        flotation_max_prob=1.0,
    )
    assert victim.flotation_probability(0.0) == pytest.approx(1.0)
    assert victim.flotation_probability(5.0) == pytest.approx(0.5)
    assert victim.flotation_probability(10.0) == 0.0
    assert victim.flotation_probability(50.0) == 0.0
    with pytest.raises(ValueError):
        victim.flotation_probability(-1.0)


def test_drop_flotation_succeeds_inside_the_radius() -> None:
    victim = DriftingVictim(
        victim_id="V1",
        pos_enu=(0.0, 0.0),
        flotation_radius_m=10.0,
        flotation_max_prob=1.0,
    )
    assert victim.drop_flotation(0.0) is True
    assert victim.state is VictimState.HOLDING_FLOTATION
    # Already holding: a second drop is a no-op success.
    assert victim.drop_flotation(0.0) is True


def test_drop_flotation_fails_outside_the_radius() -> None:
    victim = DriftingVictim(
        victim_id="V1",
        pos_enu=(0.0, 0.0),
        flotation_radius_m=5.0,
        flotation_max_prob=1.0,
    )
    assert victim.drop_flotation(50.0) is False
    assert victim.state is not VictimState.HOLDING_FLOTATION


def test_victim_random_walk_is_seeded_and_reproducible() -> None:
    def simulate(seed: int) -> tuple[float, float]:
        victim = DriftingVictim(
            victim_id="V",
            pos_enu=(0.0, 0.0),
            current_ms=(0.0, 0.0),
            walk_sigma_m=0.5,
            seed=seed,
        )
        for _ in range(20):
            victim.step(0.1)
        return victim.pos_enu

    assert simulate(7) == simulate(7)
    assert simulate(7) != simulate(8)


def test_victim_distance_and_validation() -> None:
    victim = DriftingVictim(victim_id="V1", pos_enu=(3.0, 4.0))
    assert victim.distance_to(0.0, 0.0) == pytest.approx(5.0)
    with pytest.raises(ValueError):
        DriftingVictim(victim_id="", pos_enu=(0.0, 0.0))
    with pytest.raises(ValueError):
        DriftingVictim(victim_id="V", pos_enu=(0.0, 0.0), walk_sigma_m=-1.0)
    with pytest.raises(ValueError):
        DriftingVictim(victim_id="V", pos_enu=(0.0, 0.0), stamina_s=0.0)
    with pytest.raises(ValueError):
        DriftingVictim(victim_id="V", pos_enu=(0.0, 0.0), flotation_radius_m=0.0)
    with pytest.raises(ValueError):
        DriftingVictim(
            victim_id="V", pos_enu=(0.0, 0.0), flotation_max_prob=1.5
        )
    with pytest.raises(ValueError):
        victim.step(-0.1)


# ======================================================================
# FaultInjector (§7.8)
# ======================================================================
def test_empty_injector_is_quiet() -> None:
    injector = FaultInjector()
    assert injector.link_available(0.0) is True
    assert injector.frames_available(0.0) is True
    assert injector.battery_leak_pct_s(0.0) == 0.0
    assert injector.wind_enu(0.0) == (0.0, 0.0, 0.0)


def test_link_loss_window() -> None:
    injector = FaultInjector([Fault(FaultKind.LINK_LOSS, start_s=1.0, duration_s=2.0)])
    assert injector.link_available(0.9) is True
    assert injector.link_available(1.0) is False
    assert injector.link_available(2.9) is False
    assert injector.link_available(3.0) is True


def test_frame_loss_window() -> None:
    injector = FaultInjector([Fault(FaultKind.FRAME_LOSS, start_s=1.0, duration_s=1.0)])
    assert injector.frames_available(0.5) is True
    assert injector.frames_available(1.5) is False
    assert injector.frames_available(2.5) is True


def test_battery_leak_sums_overlapping_faults() -> None:
    injector = FaultInjector(
        [
            Fault(FaultKind.BATTERY_LEAK, start_s=0.0, duration_s=5.0, magnitude=0.5),
            Fault(FaultKind.BATTERY_LEAK, start_s=1.0, duration_s=2.0, magnitude=1.0),
        ]
    )
    assert injector.battery_leak_pct_s(0.5) == pytest.approx(0.5)
    assert injector.battery_leak_pct_s(1.5) == pytest.approx(1.5)
    assert injector.battery_leak_pct_s(3.5) == pytest.approx(0.5)
    assert injector.battery_leak_pct_s(6.0) == 0.0


def test_gust_vectors_add_in_enu() -> None:
    injector = FaultInjector(
        [
            Fault(FaultKind.GUST, magnitude=2.0, direction_deg=0.0),
            Fault(FaultKind.GUST, magnitude=3.0, direction_deg=90.0),
        ]
    )
    east, north, up = injector.wind_enu(0.0)
    assert east == pytest.approx(2.0)
    assert north == pytest.approx(3.0)
    assert up == 0.0


def test_active_returns_the_strongest_fault() -> None:
    weak = Fault(FaultKind.GUST, magnitude=1.0, direction_deg=0.0)
    strong = Fault(FaultKind.GUST, magnitude=5.0, direction_deg=0.0)
    injector = FaultInjector([weak, strong])
    chosen = injector.active(FaultKind.GUST, 0.0)
    assert chosen is strong
    assert injector.active(FaultKind.LINK_LOSS, 0.0) is None


def test_fault_validation() -> None:
    with pytest.raises(ValueError):
        Fault(FaultKind.LINK_LOSS, start_s=-1.0)
    with pytest.raises(ValueError):
        Fault(FaultKind.LINK_LOSS, duration_s=0.0)
    with pytest.raises(ValueError):
        Fault(FaultKind.BATTERY_LEAK, magnitude=-0.5)
    with pytest.raises(ValueError):
        Fault(FaultKind.GUST, direction_deg=360.0)


# ======================================================================
# SimLiteAdapter — towing, battery and injected faults
# ======================================================================
async def _airborne(
    *,
    rescue: bool = True,
    faults: FaultInjector | None = None,
) -> tuple[SimLiteAdapter, InProcBus, SimClock]:
    clock = SimClock()
    bus = InProcBus()
    adapter = SimLiteAdapter(
        DRONE_ID,
        clock=clock,
        bus=bus,
        rescue=rescue,
        faults=faults,
        failsafe_timeout_s=0.0,
    )
    await adapter.connect()
    assert (await adapter.arm()).status is AckStatus.OK
    assert (await adapter.takeoff(10.0)).status is AckStatus.OK
    return adapter, bus, clock


async def test_tow_speed_cap_comes_from_thrust_margin() -> None:
    adapter, bus, _ = await _airborne()
    try:
        expected = math.sqrt(0.7 * 40.0 / 1.3)
        assert adapter.tow_speed_cap_ms == pytest.approx(expected)
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_start_tow_requires_the_payload_first() -> None:
    adapter, bus, _ = await _airborne()
    try:
        ack = await adapter.start_tow()
        assert ack.status is AckStatus.REJECTED
        assert "release" in (ack.reason or "")
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_towing_adds_drag_and_lowers_the_speed_limit() -> None:
    adapter, bus, _ = await _airborne()
    try:
        assert adapter.effective_max_speed_ms == pytest.approx(8.0)
        assert adapter.tow_drag_n(5.0) == 0.0

        assert (await adapter.release_payload()).status is AckStatus.OK
        assert (await adapter.start_tow()).status is AckStatus.OK
        assert adapter.is_towing is True

        cap = math.sqrt(0.7 * 40.0 / 1.3)
        assert adapter.effective_max_speed_ms == pytest.approx(min(8.0, cap))
        assert adapter.tow_drag_n(5.0) == pytest.approx(1.3 * 25.0)

        assert (await adapter.stop_tow()).status is AckStatus.OK
        assert adapter.is_towing is False
        assert adapter.effective_max_speed_ms == pytest.approx(8.0)
        assert adapter.tow_drag_n(5.0) == 0.0
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_payload_can_only_be_released_once() -> None:
    adapter, bus, _ = await _airborne()
    try:
        assert (await adapter.release_payload()).status is AckStatus.OK
        second = await adapter.release_payload()
        assert second.status is AckStatus.REJECTED
        assert "already" in (second.reason or "")
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_battery_drains_through_the_energy_model() -> None:
    adapter, bus, clock = await _airborne(rescue=False)
    try:
        before = adapter.battery_pct
        await clock.sleep(5.0)
        drained = before - adapter.battery_pct
        expected = adapter.energy_model.drain_pct(dt_s=5.0, speed_ms=0.0)
        assert drained == pytest.approx(expected, abs=0.05)
        assert adapter.battery_pct < before
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_battery_leak_fault_drains_faster() -> None:
    clock = SimClock()
    bus = InProcBus()
    healthy = SimLiteAdapter(
        "A", clock=clock, bus=bus, rescue=False, failsafe_timeout_s=0.0
    )
    leaking = SimLiteAdapter(
        "B",
        clock=clock,
        bus=bus,
        rescue=False,
        failsafe_timeout_s=0.0,
        faults=FaultInjector(
            [Fault(FaultKind.BATTERY_LEAK, start_s=0.0, magnitude=1.0)]
        ),
    )
    try:
        for adapter in (healthy, leaking):
            await adapter.connect()
            await adapter.arm()
            await adapter.takeoff(5.0)

        healthy_before = healthy.battery_pct
        leaking_before = leaking.battery_pct
        await clock.sleep(5.0)
        healthy_drained = healthy_before - healthy.battery_pct
        leaking_drained = leaking_before - leaking.battery_pct

        # The leak adds 1 %/s on top of the identical hover drain.
        assert leaking_drained - healthy_drained == pytest.approx(5.0, abs=0.2)
    finally:
        await healthy.disconnect()
        await leaking.disconnect()
        await bus.close()


async def test_link_loss_fault_rejects_commands_and_blanks_rssi() -> None:
    injector = FaultInjector(
        [Fault(FaultKind.LINK_LOSS, start_s=0.0, duration_s=5.0)]
    )
    clock = SimClock()
    bus = InProcBus()
    adapter = SimLiteAdapter(
        DRONE_ID,
        clock=clock,
        bus=bus,
        faults=injector,
        failsafe_timeout_s=0.0,
    )
    await adapter.connect()
    try:
        assert adapter.snapshot().link_rssi == -120.0
        ack = await adapter.arm()
        assert ack.status is AckStatus.TIMEOUT
        assert "link lost" in (ack.reason or "")

        await clock.sleep(5.0)
        assert adapter.snapshot().link_rssi == -45.0
        assert (await adapter.arm()).status is AckStatus.OK
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_gust_fault_drifts_the_drone_east() -> None:
    # The gust starts after takeoff: a sustained wind during a position move
    # is a safety-layer concern (S-09 would veto the takeoff), not something
    # the point-mass controller is expected to fight to a standstill.
    injector = FaultInjector(
        [Fault(FaultKind.GUST, start_s=10.0, magnitude=2.0, direction_deg=0.0)]
    )
    adapter, bus, clock = await _airborne(faults=injector)
    try:
        now = clock.now_mono()
        assert now < 10.0
        east_before = adapter.position_enu[0]
        await clock.sleep(10.0 - now + 2.0)
        east_after = adapter.position_enu[0]
        assert east_after - east_before == pytest.approx(4.0, abs=0.3)
        assert abs(adapter.position_enu[1]) < 0.1
    finally:
        await adapter.disconnect()
        await bus.close()


async def test_frame_loss_fault_marks_frames_unavailable() -> None:
    injector = FaultInjector(
        [Fault(FaultKind.FRAME_LOSS, start_s=12.0, duration_s=1.0)]
    )
    adapter, bus, clock = await _airborne(faults=injector)
    try:
        now = clock.now_mono()
        assert now < 12.0
        assert adapter.frames_available is True
        await clock.sleep(12.5 - now)
        assert adapter.frames_available is False
        await clock.sleep(1.0)
        assert adapter.frames_available is True
    finally:
        await adapter.disconnect()
        await bus.close()
