"""Four-phase rescue feasibility with towing (spec §6.3).

A rescue is not just "is the drone close enough?".  The unit must fly to a
*moving* target, hover while dropping a flotation device, tow the survivor to
an accessible shore point, and fly home — all above the battery reserve and
without exceeding 70 % of its maximum thrust while towing.

The four phases are exactly the ones in §6.3::

    1. transit   t1 = d(P_i, T)/v_cruise          E1 = P_cruise · t1
    2. drop      t2 = t_drop                      E2 = P_hover · t2
    3. tow       t3 = d(T, S)/v_tow               E3 = (P_hover + F_tow·v_tow/η_prop) · t3
    4. return    t4 = d(S, H_i)/v_cruise          E4 = P_cruise · t4

    E_need = k_s · (E1 + E2 + E3 + E4) + E_hold
    margin = (E_avail - E_need) / E_avail

The target position ``T`` is projected forward along its drift until the
transit time stops changing (a small fixed point).  The towing drag uses the
calibrated quadratic coefficient ``F = c·v²`` — the same convention as
Sim-Lite — rather than an assumed hydrodynamic area.

Every refusal carries machine-readable reasons (``battery``, ``wind``,
``distance``, ``thrust``, ``geofence``, ``capabilities:*``, ``state``) that
the allocator turns into a commander-facing alert.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from aegis.contracts import Capabilities
from aegis.core.world_config import GeofenceConfig

from .energy import GRAVITY, EnergyModel
from .shoreline import Point2, point_inside_geofence, project_target

__all__ = [
    "RescueConfig",
    "RescueFeasibility",
    "RescuePhase",
    "RescueUnit",
    "evaluate_rescue",
    "explain_reasons_ar",
]

_READY_STATES = frozenset({"ARMED", "HOVERING", "HOVER"})
"""DroneFSM states from which a rescue may start (§6.3)."""


@dataclass(frozen=True, slots=True)
class RescueConfig:
    """Tunable rescue constants; defaults are the ones from §6.3."""

    drop_s: float = 20.0
    hold_s: float = 30.0
    safety_factor: float = 1.3
    reserve_pct: float = 20.0
    tow_speed_ms: float = 2.0
    tow_drag_coeff_n_s2: float = 1.3
    tow_gear_mass_kg: float = 0.2
    thrust_margin: float = 0.7
    wind_limit_ms: float = 10.0

    def __post_init__(self) -> None:
        if self.drop_s < 0.0:
            raise ValueError("drop_s cannot be negative")
        if self.hold_s < 0.0:
            raise ValueError("hold_s cannot be negative")
        if self.safety_factor <= 0.0:
            raise ValueError("safety_factor must be positive")
        if not 0.0 <= self.reserve_pct <= 100.0:
            raise ValueError("reserve_pct must be in [0, 100]")
        if self.tow_speed_ms <= 0.0:
            raise ValueError("tow_speed_ms must be positive")
        if self.tow_drag_coeff_n_s2 < 0.0:
            raise ValueError("tow_drag_coeff_n_s2 cannot be negative")
        if self.tow_gear_mass_kg < 0.0:
            raise ValueError("tow_gear_mass_kg cannot be negative")
        if not 0.0 < self.thrust_margin <= 1.0:
            raise ValueError("thrust_margin must be in (0, 1]")
        if self.wind_limit_ms < 0.0:
            raise ValueError("wind_limit_ms cannot be negative")

    def tow_drag_n(self, speed_ms: float) -> float:
        """Quadratic tow drag ``c·v²`` in newtons."""
        return self.tow_drag_coeff_n_s2 * speed_ms * speed_ms


@dataclass(frozen=True, slots=True)
class RescueUnit:
    """A candidate rescue vehicle with its current state."""

    drone_id: str
    home_enu: Point2
    battery_pct: float
    capabilities: Capabilities
    state: str = "ARMED"
    max_speed_ms: float | None = None

    def __post_init__(self) -> None:
        if not self.drone_id:
            raise ValueError("drone_id must be non-empty")
        if not 0.0 <= self.battery_pct <= 100.0:
            raise ValueError("battery_pct must be in [0, 100]")
        if not self.state:
            raise ValueError("state must be non-empty")
        if self.max_speed_ms is not None and self.max_speed_ms <= 0.0:
            raise ValueError("max_speed_ms must be positive")


@dataclass(frozen=True, slots=True)
class RescuePhase:
    """One phase of the rescue with its duration and energy cost."""

    name: str
    distance_m: float
    speed_ms: float
    duration_s: float
    energy_wh: float


@dataclass(frozen=True, slots=True)
class RescueFeasibility:
    """Verdict plus every number the commander needs to judge it."""

    unit_id: str
    feasible: bool
    target_enu: Point2
    shore_enu: Point2
    energy_need_wh: float
    energy_available_wh: float
    margin: float
    thrust_n: float
    thrust_limit_n: float
    tow_drag_n: float
    eta_s: float
    completion_s: float
    phases: tuple[RescuePhase, ...] = ()
    reasons: tuple[str, ...] = ()
    config: RescueConfig = field(default_factory=RescueConfig)

    @property
    def primary_reason(self) -> str | None:
        """First refusal reason, or ``None`` when feasible."""
        return self.reasons[0] if self.reasons else None

    def explain_ar(self) -> str:
        """Arabic one-line explanation used in alerts and reports."""
        if self.feasible:
            return (
                f"{self.unit_id}: جدوى مؤكدة، هامش الطاقة "
                f"{self.margin * 100.0:.1f}%، زمن الوصول {self.eta_s:.0f} ثانية."
            )
        return f"{self.unit_id}: {explain_reasons_ar(self.reasons)}"


_REASON_AR: dict[str, str] = {
    "battery": "البطارية غير كافية للمهمة كاملة",
    "distance": "المسافة إلى الهدف أكبر من مدى الوحدة",
    "wind": "الرياح تتجاوز الحد المسموح",
    "thrust": "قيد الدفع أثناء السحب غير محقق",
    "geofence": "الهدف أو نقطة الشاطئ خارج حدود الطيران",
    "state": "حالة الدرون ليست جاهزة (ARMED/HOVERING)",
    "energy_model": "لا يوجد نموذج طاقة معلن للوحدة",
    "capabilities:payload_drop": "الوحدة لا تملك إسقاط حمولة",
    "capabilities:tow_hook": "الوحدة لا تملك خط سحب",
}


def explain_reasons_ar(reasons: Sequence[str]) -> str:
    """Translate machine reason codes into one Arabic sentence."""
    if not reasons:
        return "لا أسباب مسجلة"
    labels = [_REASON_AR.get(reason, reason) for reason in reasons]
    return "؛ ".join(dict.fromkeys(labels))


def _project_arrival(
    target_enu: Point2,
    drift_ms: Point2,
    home_enu: Point2,
    v_cruise_ms: float,
) -> tuple[Point2, float]:
    """Fixed point of ``T = T0 + v_drift·t1`` and ``t1 = d(home,T)/v``."""
    target = target_enu
    transit_s = math.dist(home_enu, target) / v_cruise_ms
    for _ in range(4):
        target = project_target(target_enu, drift_ms, transit_s)
        transit_s = math.dist(home_enu, target) / v_cruise_ms
    return target, transit_s


def evaluate_rescue(
    unit: RescueUnit,
    *,
    target_enu: Point2,
    shore_enu: Point2,
    drift_ms: Point2 = (0.0, 0.0),
    config: RescueConfig | None = None,
    geofence: GeofenceConfig | None = None,
    wind_ms: float = 0.0,
) -> RescueFeasibility:
    """Evaluate the full four-phase rescue for one unit (§6.3)."""
    cfg = RescueConfig() if config is None else config
    if wind_ms < 0.0:
        raise ValueError("wind_ms cannot be negative")

    reasons: list[str] = []
    capabilities = unit.capabilities
    energy = capabilities.energy

    if not capabilities.has_payload_drop:
        reasons.append("capabilities:payload_drop")
    if not capabilities.has_tow_hook:
        reasons.append("capabilities:tow_hook")
    if unit.state.upper() not in _READY_STATES:
        reasons.append("state")
    if wind_ms > cfg.wind_limit_ms:
        reasons.append("wind")
    if not point_inside_geofence(target_enu, geofence) or not point_inside_geofence(
        shore_enu, geofence
    ):
        reasons.append("geofence")

    if energy is None:
        reasons.append("energy_model")
        return RescueFeasibility(
            unit_id=unit.drone_id,
            feasible=False,
            target_enu=target_enu,
            shore_enu=shore_enu,
            energy_need_wh=0.0,
            energy_available_wh=0.0,
            margin=0.0,
            thrust_n=0.0,
            thrust_limit_n=0.0,
            tow_drag_n=0.0,
            eta_s=0.0,
            completion_s=0.0,
            reasons=tuple(reasons),
            config=cfg,
        )

    model = EnergyModel(energy)
    available_wh = model.available_wh(unit.battery_pct, reserve_pct=cfg.reserve_pct)
    cruise_speed = energy.v_cruise_ms
    if unit.max_speed_ms is not None:
        cruise_speed = min(cruise_speed, unit.max_speed_ms)
    if cruise_speed <= 0.0:
        raise ValueError("effective cruise speed must be positive")

    target, transit_s = _project_arrival(
        target_enu, drift_ms, unit.home_enu, cruise_speed
    )
    tow_distance = math.dist(target, shore_enu)
    return_distance = math.dist(shore_enu, unit.home_enu)
    tow_speed = cfg.tow_speed_ms
    tow_drag = cfg.tow_drag_n(tow_speed)

    mass_tow = energy.mass_empty_kg + cfg.tow_gear_mass_kg

    energy_transit = energy.p_cruise_w * transit_s / 3600.0
    energy_drop = energy.p_hover_w * cfg.drop_s / 3600.0
    tow_power = energy.p_hover_w + tow_drag * tow_speed / energy.eta_prop
    energy_tow = tow_power * (tow_distance / tow_speed) / 3600.0
    energy_return = energy.p_cruise_w * (return_distance / cruise_speed) / 3600.0
    energy_hold = energy.p_hover_w * cfg.hold_s / 3600.0

    energy_need = (
        cfg.safety_factor
        * (energy_transit + energy_drop + energy_tow + energy_return)
        + energy_hold
    )
    margin = (
        (available_wh - energy_need) / available_wh if available_wh > 0.0 else -1.0
    )

    thrust = math.hypot(mass_tow * GRAVITY, tow_drag)
    thrust_limit = cfg.thrust_margin * energy.thrust_max_n

    if cfg.safety_factor * energy_transit > available_wh:
        reasons.append("distance")
    elif energy_need > available_wh:
        reasons.append("battery")
    if thrust > thrust_limit:
        reasons.append("thrust")

    phases = (
        RescuePhase(
            name="TRANSIT",
            distance_m=math.dist(unit.home_enu, target),
            speed_ms=cruise_speed,
            duration_s=transit_s,
            energy_wh=energy_transit,
        ),
        RescuePhase(
            name="DROPPING",
            distance_m=0.0,
            speed_ms=0.0,
            duration_s=cfg.drop_s,
            energy_wh=energy_drop,
        ),
        RescuePhase(
            name="TOWING",
            distance_m=tow_distance,
            speed_ms=tow_speed,
            duration_s=tow_distance / tow_speed,
            energy_wh=energy_tow,
        ),
        RescuePhase(
            name="RETURN",
            distance_m=return_distance,
            speed_ms=cruise_speed,
            duration_s=return_distance / cruise_speed,
            energy_wh=energy_return,
        ),
    )

    return RescueFeasibility(
        unit_id=unit.drone_id,
        feasible=not reasons,
        target_enu=target,
        shore_enu=shore_enu,
        energy_need_wh=energy_need,
        energy_available_wh=available_wh,
        margin=margin,
        thrust_n=thrust,
        thrust_limit_n=thrust_limit,
        tow_drag_n=tow_drag,
        eta_s=transit_s,
        completion_s=sum(phase.duration_s for phase in phases),
        phases=phases,
        reasons=tuple(dict.fromkeys(reasons)),
        config=cfg,
    )
