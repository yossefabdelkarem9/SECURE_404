"""Hungarian rescue allocation with explicit refusals (spec §6.5).

For every open incident and every rescue unit the allocator computes::

    C_ij = w1 · ETA_ij/ETA_ref + w2 · (1 - margin_ij) + w3 · risk_ij
    C_ij = INF   if feasible_ij = False

and solves the resulting matrix with
``scipy.optimize.linear_sum_assignment``.  Multiple simultaneous incidents
are ordered by the priorities of §6.5: explicit commander priority, then
confirmation confidence, then drift toward deeper water, then time since
detection (oldest first).

When no unit is feasible the allocator does **not** silently drop the
incident.  It returns an :class:`UnassignedIncident` carrying the reasons
(battery, wind, distance, thrust, ...) and a :class:`GroundTeamDispatch`
destined for the ``DISPATCH_GROUND_TEAM`` event, so the commander sees the
deficit and the ground team gets the shore point immediately.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Polygon

from aegis.core.world_config import GeofenceConfig, ShorelineConfig

from .feasibility import (
    RescueConfig,
    RescueFeasibility,
    RescueUnit,
    evaluate_rescue,
    explain_reasons_ar,
)
from .shoreline import Point2, ShoreChoice, choose_shore_point

__all__ = [
    "Allocation",
    "AllocationResult",
    "AllocatorConfig",
    "GroundTeamDispatch",
    "Incident",
    "UnassignedIncident",
    "allocate",
    "ground_team_event_payload",
]

_INFEASIBLE = 1e9
"""Finite stand-in for ``INF`` so the Hungarian solver stays well-defined."""


@dataclass(frozen=True, slots=True)
class Incident:
    """One confirmed target that needs a rescue decision."""

    incident_id: str
    target_enu: Point2
    drift_ms: Point2 = (0.0, 0.0)
    confidence: float = 1.0
    detected_at_s: float = 0.0
    drift_toward_depth_ms: float = 0.0
    priority: int = 0

    def __post_init__(self) -> None:
        if not self.incident_id:
            raise ValueError("incident_id must be non-empty")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be in [0, 1]")
        if self.detected_at_s < 0.0:
            raise ValueError("detected_at_s cannot be negative")
        if self.drift_toward_depth_ms < 0.0:
            raise ValueError("drift_toward_depth_ms cannot be negative")

    def priority_key(self, now_s: float) -> tuple[float, float, float, float]:
        """Sort key: commander priority, confidence, drift depth, age."""
        del now_s  # age is encoded by the absolute detection time
        return (
            -float(self.priority),
            -self.confidence,
            -self.drift_toward_depth_ms,
            self.detected_at_s,
        )


@dataclass(frozen=True, slots=True)
class AllocatorConfig:
    """Cost weights and reference scales from §6.5."""

    w_eta: float = 0.6
    w_margin: float = 0.3
    w_risk: float = 0.1
    eta_ref_s: float | None = None
    risk_distance_m: float = 500.0
    rescue: RescueConfig = field(default_factory=RescueConfig)

    def __post_init__(self) -> None:
        weights = (self.w_eta, self.w_margin, self.w_risk)
        if any(weight < 0.0 for weight in weights):
            raise ValueError("cost weights cannot be negative")
        if sum(weights) <= 0.0:
            raise ValueError("at least one cost weight must be positive")
        if self.eta_ref_s is not None and self.eta_ref_s <= 0.0:
            raise ValueError("eta_ref_s must be positive")
        if self.risk_distance_m <= 0.0:
            raise ValueError("risk_distance_m must be positive")


@dataclass(frozen=True, slots=True)
class Allocation:
    """One incident-to-unit assignment with the full feasibility record."""

    incident_id: str
    drone_id: str
    cost: float
    eta_s: float
    margin: float
    feasibility: RescueFeasibility

    @property
    def shore_enu(self) -> Point2:
        """Hand-over point chosen for this incident."""
        return self.feasibility.shore_enu


@dataclass(frozen=True, slots=True)
class UnassignedIncident:
    """An incident with no feasible rescue unit and the reasons why."""

    incident_id: str
    reasons: tuple[str, ...]
    message_ar: str


@dataclass(frozen=True, slots=True)
class GroundTeamDispatch:
    """Immediate ground-team alert when an air rescue is impossible."""

    incident_id: str
    shore_point: Point2 | None
    access_id: str | None
    reasons: tuple[str, ...]
    message_ar: str


@dataclass(frozen=True, slots=True)
class AllocationResult:
    """Assignments, refusals and the raw cost matrix for audit."""

    assignments: tuple[Allocation, ...]
    unassigned: tuple[UnassignedIncident, ...]
    ground_team_dispatches: tuple[GroundTeamDispatch, ...]
    matrix: tuple[tuple[float, ...], ...]
    incident_ids: tuple[str, ...]
    unit_ids: tuple[str, ...]

    @property
    def ground_team_required(self) -> bool:
        """Whether at least one incident needs the ground team."""
        return bool(self.ground_team_dispatches)

    def for_incident(self, incident_id: str) -> Allocation | None:
        """Return the assignment for one incident, if any."""
        for assignment in self.assignments:
            if assignment.incident_id == incident_id:
                return assignment
        return None


def _risk(
    feasibility: RescueFeasibility,
    config: AllocatorConfig,
) -> float:
    tow_distance = math.dist(feasibility.target_enu, feasibility.shore_enu)
    return min(1.0, tow_distance / config.risk_distance_m)


def _cost(
    feasibility: RescueFeasibility,
    *,
    eta_ref_s: float,
    config: AllocatorConfig,
) -> float:
    eta_term = feasibility.eta_s / eta_ref_s
    margin_term = 1.0 - min(1.0, max(0.0, feasibility.margin))
    return (
        config.w_eta * eta_term
        + config.w_margin * margin_term
        + config.w_risk * _risk(feasibility, config)
    )


def _refusal_message(
    incident: Incident,
    reasons: Sequence[str],
    shore: ShoreChoice,
) -> str:
    if reasons == ("no_units",):
        detail = "لا توجد وحدات إنقاذ مسجلة"
    elif "shore" in reasons:
        detail = f"لا توجد نقطة شاطئ صالحة ({shore.reason or 'غير معروفة'})"
    else:
        detail = explain_reasons_ar(reasons)
    target = f"({incident.target_enu[0]:.0f}, {incident.target_enu[1]:.0f})"
    return f"الحادثة {incident.incident_id} عند {target}: {detail}."


def _ground_team_message(
    incident: Incident,
    shore: ShoreChoice,
    reasons: Sequence[str],
) -> str:
    destination = (
        f"نقطة {shore.access_id}"
        if shore.access_id is not None
        else "أقرب نقطة شاطئ متاحة"
    )
    return (
        f"تنبيه عجز إنقاذ جوي للحادثة {incident.incident_id}: "
        f"{_refusal_message(incident, reasons, shore)} "
        f"تم توجيه فريق بري إلى {destination}."
    )


def allocate(
    incidents: Sequence[Incident],
    units: Sequence[RescueUnit],
    *,
    shoreline: ShorelineConfig,
    ground_team_base_enu: Point2,
    now_s: float = 0.0,
    config: AllocatorConfig | None = None,
    geofence: GeofenceConfig | None = None,
    wind_ms: float = 0.0,
    obstacles: Sequence[Polygon] = (),
) -> AllocationResult:
    """Assign rescue units to incidents, or explain why nobody can go."""
    cfg = AllocatorConfig() if config is None else config
    ordered_incidents = sorted(incidents, key=lambda item: item.priority_key(now_s))
    ordered_units = sorted(units, key=lambda unit: unit.drone_id)

    incident_ids = [item.incident_id for item in ordered_incidents]
    if len(incident_ids) != len(set(incident_ids)):
        raise ValueError("incident ids must be unique")
    unit_ids = [unit.drone_id for unit in ordered_units]
    if len(unit_ids) != len(set(unit_ids)):
        raise ValueError("unit ids must be unique")

    shores: list[ShoreChoice] = []
    feasibilities: list[list[RescueFeasibility]] = []
    for incident in ordered_incidents:
        shore = choose_shore_point(
            incident.target_enu,
            shoreline,
            ground_team_base_enu,
            v_tow_ms=cfg.rescue.tow_speed_ms,
            beta=0.5,
            obstacles=obstacles,
            geofence=geofence,
        )
        shores.append(shore)
        row: list[RescueFeasibility] = []
        if shore.feasible and shore.point is not None:
            for unit in ordered_units:
                row.append(
                    evaluate_rescue(
                        unit,
                        target_enu=incident.target_enu,
                        shore_enu=shore.point,
                        drift_ms=incident.drift_ms,
                        config=cfg.rescue,
                        geofence=geofence,
                        wind_ms=wind_ms,
                    )
                )
        feasibilities.append(row)

    eta_ref = cfg.eta_ref_s
    if eta_ref is None:
        finite = [
            feasibility.eta_s
            for row in feasibilities
            for feasibility in row
            if feasibility.feasible
        ]
        eta_ref = max(1.0, max(finite, default=1.0))

    matrix = np.full(
        (len(ordered_incidents), len(ordered_units)),
        _INFEASIBLE,
        dtype=np.float64,
    )
    for row_index, (shore, row) in enumerate(zip(shores, feasibilities, strict=True)):
        if not shore.feasible:
            continue
        for column_index, feasibility in enumerate(row):
            if feasibility.feasible:
                matrix[row_index, column_index] = _cost(
                    feasibility, eta_ref_s=eta_ref, config=cfg
                )

    assigned_columns: dict[int, int] = {}
    if ordered_incidents and ordered_units:
        rows, columns = linear_sum_assignment(matrix)
        for row_index, column_index in zip(rows, columns, strict=True):
            if matrix[row_index, column_index] < _INFEASIBLE:
                assigned_columns[int(row_index)] = int(column_index)

    assignments: list[Allocation] = []
    unassigned: list[UnassignedIncident] = []
    dispatches: list[GroundTeamDispatch] = []

    for row_index, incident in enumerate(ordered_incidents):
        shore = shores[row_index]
        assigned_column = assigned_columns.get(row_index)
        if assigned_column is not None:
            feasibility = feasibilities[row_index][assigned_column]
            assignments.append(
                Allocation(
                    incident_id=incident.incident_id,
                    drone_id=feasibility.unit_id,
                    cost=float(matrix[row_index, assigned_column]),
                    eta_s=feasibility.eta_s,
                    margin=feasibility.margin,
                    feasibility=feasibility,
                )
            )
            continue

        if not shore.feasible:
            reasons: tuple[str, ...] = ("shore",)
        elif not ordered_units:
            reasons = ("no_units",)
        else:
            reasons = tuple(
                dict.fromkeys(
                    reason
                    for feasibility in feasibilities[row_index]
                    for reason in feasibility.reasons
                )
            )
            if not reasons:
                reasons = ("unassigned",)

        message = _refusal_message(incident, reasons, shore)
        unassigned.append(
            UnassignedIncident(
                incident_id=incident.incident_id,
                reasons=reasons,
                message_ar=message,
            )
        )
        dispatches.append(
            GroundTeamDispatch(
                incident_id=incident.incident_id,
                shore_point=shore.point,
                access_id=shore.access_id,
                reasons=reasons,
                message_ar=_ground_team_message(incident, shore, reasons),
            )
        )

    return AllocationResult(
        assignments=tuple(assignments),
        unassigned=tuple(unassigned),
        ground_team_dispatches=tuple(dispatches),
        matrix=tuple(tuple(float(value) for value in row) for row in matrix),
        incident_ids=tuple(incident_ids),
        unit_ids=tuple(unit_ids),
    )


def ground_team_event_payload(dispatch: GroundTeamDispatch) -> dict[str, Any]:
    """Payload for the ``DISPATCH_GROUND_TEAM`` event (§6.5)."""
    payload: dict[str, Any] = {
        "incident_id": dispatch.incident_id,
        "access_id": dispatch.access_id,
        "reasons": list(dispatch.reasons),
        "message_ar": dispatch.message_ar,
    }
    if dispatch.shore_point is not None:
        payload["shore_enu"] = list(dispatch.shore_point)
    return payload
