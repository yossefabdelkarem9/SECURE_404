"""Energy model (spec §6.1).

The authoritative numbers are **measured** and live in
:class:`~aegis.contracts.EnergySpec` (`p_hover_w`, `p_cruise_w`,
`v_cruise_ms`).  This module turns them into the quantities the simulator and
the planner need:

- ``available_wh`` — energy usable above the safety reserve;
- ``power_w`` — hover/cruise interpolation plus tow drag;
- ``drain_pct`` — battery percentage consumed over a time step;
- ``return_energy_wh`` — energy needed to fly a distance back home.

Momentum theory (:meth:`EnergyModel.hover_power_estimate_w`) is kept as an
*initial estimate only*, exactly as §6.1 requires: it is used to sanity-check
a missing measurement, never to override one.  All functions are pure and
deterministic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from aegis.contracts import EnergySpec

__all__ = ["AIR_DENSITY", "GRAVITY", "EnergyModel"]

GRAVITY = 9.80665
"""Standard gravity in m/s²."""

AIR_DENSITY = 1.225
"""Sea-level air density in kg/m³."""

_MIN_SPEED_MS = 1e-6


@dataclass(frozen=True, slots=True)
class EnergyModel:
    """Battery, power and endurance arithmetic for one platform.

    ``rotor_area_m2`` is the total disc area of all rotors and is only used
    by the momentum-theory estimate; ``eta_hover`` and ``k_cruise`` are the
    efficiency and cruise factors from §6.1.
    """

    spec: EnergySpec
    rotor_area_m2: float = 0.09
    eta_hover: float = 0.7
    k_cruise: float = 1.2

    def __post_init__(self) -> None:
        if self.rotor_area_m2 <= 0.0:
            raise ValueError("rotor_area_m2 must be positive")
        if not 0.0 < self.eta_hover <= 1.0:
            raise ValueError("eta_hover must be in (0, 1]")
        if self.k_cruise <= 0.0:
            raise ValueError("k_cruise must be positive")

    # ------------------------------------------------------------------
    # Capacity
    # ------------------------------------------------------------------
    @property
    def capacity_wh(self) -> float:
        """Usable capacity after state-of-health degradation."""
        return self.spec.e_cap_wh * self.spec.soh

    @property
    def mass_kg(self) -> float:
        """All-up mass with the payload attached."""
        return self.spec.mass_empty_kg + self.spec.mass_payload_kg

    def available_wh(self, battery_pct: float, *, reserve_pct: float = 20.0) -> float:
        """Energy above ``reserve_pct``, in watt-hours (§6.1)."""
        usable_pct = max(0.0, battery_pct - reserve_pct)
        return usable_pct / 100.0 * self.capacity_wh

    # ------------------------------------------------------------------
    # Power
    # ------------------------------------------------------------------
    def hover_power_estimate_w(self, mass_kg: float | None = None) -> float:
        """Momentum-theory hover power (initial estimate only, §6.1).

        ``P = (m·g)^1.5 / (sqrt(2·rho·A) · eta)``
        """
        mass = self.mass_kg if mass_kg is None else mass_kg
        if mass <= 0.0:
            raise ValueError("mass_kg must be positive")
        thrust = mass * GRAVITY
        disc = math.sqrt(2.0 * AIR_DENSITY * self.rotor_area_m2) * self.eta_hover
        return math.pow(thrust, 1.5) / disc

    def cruise_power_estimate_w(self, mass_kg: float | None = None) -> float:
        """Cruise power estimate: ``k_c·P_hover`` (§6.1)."""
        return self.k_cruise * self.hover_power_estimate_w(mass_kg)

    def power_w(self, *, speed_ms: float, extra_drag_n: float = 0.0) -> float:
        """Electrical power at ``speed_ms``, including an optional extra drag.

        Measured hover/cruise values are interpolated linearly between 0 and
        the measured cruise speed.  ``extra_drag_n`` models the tow load and
        costs ``F·v/eta_prop`` (the same expression as §6.3).
        """
        speed = abs(speed_ms)
        if extra_drag_n < 0.0:
            raise ValueError("extra_drag_n cannot be negative")

        if speed <= _MIN_SPEED_MS:
            base = self.spec.p_hover_w
        else:
            blend = min(1.0, speed / self.spec.v_cruise_ms)
            base = self.spec.p_hover_w + (
                self.spec.p_cruise_w - self.spec.p_hover_w
            ) * blend

        if extra_drag_n > 0.0:
            base += extra_drag_n * speed / self.spec.eta_prop
        return base

    # ------------------------------------------------------------------
    # Consumption
    # ------------------------------------------------------------------
    def drain_pct(
        self,
        *,
        dt_s: float,
        speed_ms: float,
        extra_drag_n: float = 0.0,
    ) -> float:
        """Battery percentage consumed in ``dt_s`` seconds."""
        if dt_s < 0.0:
            raise ValueError("dt_s cannot be negative")
        if dt_s == 0.0:
            return 0.0
        power_w = self.power_w(speed_ms=speed_ms, extra_drag_n=extra_drag_n)
        energy_wh = power_w * dt_s / 3600.0
        return energy_wh / self.capacity_wh * 100.0

    def endurance_s(
        self,
        battery_pct: float,
        *,
        reserve_pct: float = 20.0,
        speed_ms: float = 0.0,
        extra_drag_n: float = 0.0,
    ) -> float:
        """Seconds of flight left above the reserve at a given speed."""
        power = self.power_w(speed_ms=speed_ms, extra_drag_n=extra_drag_n)
        return self.available_wh(battery_pct, reserve_pct=reserve_pct) * 3600.0 / power

    def return_energy_wh(self, distance_m: float) -> float:
        """Energy to cruise ``distance_m`` back home (cruise power times time)."""
        if distance_m < 0.0:
            raise ValueError("distance_m cannot be negative")
        hours = distance_m / self.spec.v_cruise_ms / 3600.0
        return self.spec.p_cruise_w * hours
