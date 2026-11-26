"""Mandatory plan validation V-01…V-12 (spec §7.14).

A plan is not executed because it parses: it is executed because all twelve
checks below passed.  Each check is independent, returns human-readable
reasons, and never mutates the plan.

=====  ==========================================================
code   check
=====  ==========================================================
V-01   schema, closed enums, step parameter vocabulary
V-02   area inside the geofence, area limit, gazetteer consistency
V-03   altitude bounds (plan, geofence, drop altitude)
V-04   required roles exist in the fleet
V-05   steps and rescue sequences match the units' capabilities
V-06   coverage is feasible with the available scouts (§6.2)
V-07   a rescue unit and an accessible shore point exist
V-08   irreversible rescue actions require L1/L2 approval
V-09   step ordering (TAKEOFF first, RTL last, LAND only after RTL)
V-10   size limits (≤ 20 steps, ≤ 10 rules, ≤ 256 vertices)
V-11   free-text sanitisation (control characters, prompt fences)
V-12   mission time against energy, including the rescue phases
=====  ==========================================================

The validator is deterministic: same plan + same fleet + same settings
produce the same issue list, in the same order.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from shapely.geometry import Polygon as ShapelyPolygon

from aegis.contracts import (
    ActionType,
    ApprovalLevel,
    ApprovalRequirement,
    DroneRole,
    MissionPlan,
    MissionType,
    RescueStep,
)
from aegis.core import (
    Fleet,
    GeofenceConfig,
    ShorelineConfig,
    ZonesConfig,
    load_fleet_registry,
    load_geofence,
    load_shoreline,
    load_zones,
)
from aegis.planning import (
    CoverageConfig,
    RescueConfig,
    RescueUnit,
    ScoutState,
    choose_shore_point,
    evaluate_rescue,
    explain_reasons_ar,
    plan_coverage,
)

from .plan_compiler import PlanningSettings

__all__ = [
    "CHECK_CODES",
    "PlanIssue",
    "PlanValidationError",
    "PlanValidationResult",
    "assert_valid_plan",
    "validate_plan",
]

CHECK_CODES: tuple[str, ...] = tuple(f"V-{index:02d}" for index in range(1, 13))

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FORBIDDEN_TEXT = (
    "</operator_command>",
    "<operator_command>",
    "<script",
    "javascript:",
)
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_SYSTEM_TYPES = frozenset({MissionType.STATUS_QUERY, MissionType.ABORT})
_INDOOR_ACTIONS = frozenset(
    {
        ActionType.PREFLIGHT_BENCH,
        ActionType.TETHERED_HOVER,
        ActionType.VISUAL_YAW_SEARCH,
        ActionType.VISUAL_CENTERING,
        ActionType.CAPTURE_EVENT,
    }
)

_PARAM_SPECS: dict[ActionType, tuple[frozenset[str], frozenset[str]]] = {
    ActionType.TAKEOFF: (frozenset({"alt_m"}), frozenset({"alt_m"})),
    ActionType.GOTO: (
        frozenset({"e", "n", "u", "yaw"}),
        frozenset({"e", "n", "u"}),
    ),
    ActionType.ORBIT: (
        frozenset({"center_e", "center_n", "radius_m", "altitude_m", "turns"}),
        frozenset({"center_e", "center_n", "radius_m"}),
    ),
    ActionType.GRID_SCAN: (frozenset({"sector"}), frozenset({"sector"})),
    ActionType.HOVER_AND_TRACK: (
        frozenset({"target_id", "altitude_m"}),
        frozenset(),
    ),
    ActionType.RETURN_TO_LAUNCH: (frozenset(), frozenset()),
    ActionType.LAND: (frozenset(), frozenset()),
    ActionType.HOLD: (frozenset({"duration_s"}), frozenset()),
    ActionType.PREFLIGHT_BENCH: (frozenset(), frozenset()),
    ActionType.TETHERED_HOVER: (frozenset({"thrust"}), frozenset({"thrust"})),
    ActionType.VISUAL_YAW_SEARCH: (frozenset({"rate_dps"}), frozenset()),
    ActionType.VISUAL_CENTERING: (frozenset({"target_class"}), frozenset()),
    ActionType.CAPTURE_EVENT: (frozenset({"label"}), frozenset()),
}

_NUMERIC_PARAMS = frozenset(
    {
        "alt_m",
        "e",
        "n",
        "u",
        "yaw",
        "center_e",
        "center_n",
        "radius_m",
        "altitude_m",
        "turns",
        "duration_s",
        "thrust",
        "rate_dps",
    }
)

_ACTION_SUPPORT: dict[ActionType, str] = {
    ActionType.TAKEOFF: "takeoff",
    ActionType.GOTO: "goto_local",
    ActionType.ORBIT: "goto_local",
    ActionType.GRID_SCAN: "goto_local",
    ActionType.HOVER_AND_TRACK: "goto_local",
    ActionType.RETURN_TO_LAUNCH: "rtl",
    ActionType.LAND: "land",
    ActionType.PREFLIGHT_BENCH: "attitude_target",
    ActionType.TETHERED_HOVER: "attitude_target",
    ActionType.VISUAL_YAW_SEARCH: "attitude_target",
    ActionType.VISUAL_CENTERING: "attitude_target",
    ActionType.CAPTURE_EVENT: "mjpeg_video",
}

_RESCUE_SUPPORTS = frozenset(
    {"takeoff", "goto_local", "rtl", "land", "release_payload", "start_tow", "stop_tow"}
)


@dataclass(frozen=True, slots=True)
class PlanIssue:
    """One failed check with a machine code and a readable reason."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class PlanValidationResult:
    """Outcome of :func:`validate_plan`."""

    plan_id: str
    issues: tuple[PlanIssue, ...]
    checked: tuple[str, ...]
    metrics: Mapping[str, float] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """Whether every check passed."""
        return not self.issues

    @property
    def codes(self) -> tuple[str, ...]:
        """Codes that failed, in check order."""
        return tuple(dict.fromkeys(issue.code for issue in self.issues))

    def messages_for(self, code: str) -> tuple[str, ...]:
        """All messages produced by one check."""
        return tuple(issue.message for issue in self.issues if issue.code == code)

    def raise_for_errors(self) -> None:
        """Raise :class:`PlanValidationError` when anything failed."""
        if self.issues:
            raise PlanValidationError(self)

    def summary_ar(self) -> str:
        """Arabic one-paragraph summary for the approval screen."""
        if self.ok:
            return "اجتازت الخطة كل فحوص المدقق (V-01…V-12)."
        lines = [f"رُفضت الخطة ({', '.join(self.codes)}):"]
        lines.extend(f"- {issue.code}: {issue.message}" for issue in self.issues)
        return "\n".join(lines)


class PlanValidationError(RuntimeError):
    """Raised by :func:`assert_valid_plan` with the full result attached."""

    def __init__(self, result: PlanValidationResult) -> None:
        super().__init__(result.summary_ar())
        self.result = result


@dataclass
class _Context:
    plan: MissionPlan
    zones: ZonesConfig
    geofence: GeofenceConfig
    fleet: Fleet
    shoreline: ShorelineConfig
    settings: PlanningSettings
    battery_pct: Mapping[str, float]
    wind_ms: float
    state: dict[str, Any] = field(default_factory=dict)


def _is_system(plan: MissionPlan) -> bool:
    return plan.mission_type in _SYSTEM_TYPES


def _battery(ctx: _Context, drone_id: str) -> float:
    value = float(ctx.battery_pct.get(drone_id, 100.0))
    return min(100.0, max(0.0, value))


# ----------------------------------------------------------------------
# V-01 — schema and enums
# ----------------------------------------------------------------------
def _check_v01(ctx: _Context) -> list[str]:
    plan = ctx.plan
    messages: list[str] = []
    expected = list(range(1, len(plan.steps) + 1))
    if [step.id for step in plan.steps] != expected:
        messages.append("step ids must be contiguous starting at 1")
    for step in plan.steps:
        allowed, required = _PARAM_SPECS[step.action]
        extra = sorted(set(step.params) - allowed)
        missing = sorted(required - set(step.params))
        if extra:
            messages.append(f"step {step.id} ({step.action}) has unknown params {extra}")
        if missing:
            messages.append(f"step {step.id} ({step.action}) misses params {missing}")
        for key, value in step.params.items():
            if key not in _NUMERIC_PARAMS:
                continue
            if isinstance(value, bool) or not isinstance(value, int | float):
                messages.append(f"step {step.id} param {key} must be numeric")
            elif not math.isfinite(float(value)):
                messages.append(f"step {step.id} param {key} must be finite")
        if "turns" in step.params and (
            not isinstance(step.params["turns"], int) or step.params["turns"] < 1
        ):
            messages.append(f"step {step.id} turns must be an integer >= 1")
        if "radius_m" in step.params and float(step.params["radius_m"]) <= 0.0:
            messages.append(f"step {step.id} radius_m must be positive")
        if "duration_s" in step.params and float(step.params["duration_s"]) < 0.0:
            messages.append(f"step {step.id} duration_s cannot be negative")
    if plan.coverage.altitude_m <= 0.0:
        messages.append("coverage altitude must be positive")
    if not 0.0 <= plan.coverage.overlap < 1.0:
        messages.append("coverage overlap must be in [0, 1)")
    if plan.coverage.speed_ms <= 0.0:
        messages.append("coverage speed must be positive")
    if plan.constraints.min_alt_m > plan.constraints.max_alt_m:
        messages.append("min_alt_m cannot exceed max_alt_m")
    return messages


# ----------------------------------------------------------------------
# V-02 — area inside geofence, size, gazetteer consistency
# ----------------------------------------------------------------------
def _check_v02(ctx: _Context) -> list[str]:
    plan = ctx.plan
    messages: list[str] = []
    try:
        area = ShapelyPolygon(plan.area.polygon_enu)
    except (TypeError, ValueError) as exc:
        return [f"area polygon is invalid: {exc}"]
    if not area.is_valid or area.area <= 0.0:
        return ["area polygon is self-intersecting or empty"]
    ctx.state["area_m2"] = float(area.area)
    if area.area > ctx.settings.max_area_m2 + 1e-6:
        messages.append(
            f"area {area.area:.0f} m² exceeds the limit {ctx.settings.max_area_m2:.0f} m²"
        )
    boundary = ShapelyPolygon(ctx.geofence.boundary_enu)
    if not boundary.covers(area):
        messages.append("area is not fully inside the geofence")

    if _is_system(plan):
        if plan.area.zone_id != "SYSTEM":
            messages.append("system missions must use the SYSTEM area")
        return messages
    if plan.area.zone_id == "DRAWN":
        return messages
    zone = ctx.zones.get(plan.area.zone_id)
    if zone is None:
        messages.append(f"zone {plan.area.zone_id!r} is not in zones.yaml")
        return messages
    gazetteer = [(float(east), float(north)) for east, north in zone.polygon_enu]
    planned = [(float(east), float(north)) for east, north in plan.area.polygon_enu]
    if planned != gazetteer:
        messages.append("area polygon does not match the gazetteer zone")
    return messages


# ----------------------------------------------------------------------
# V-03 — altitude bounds
# ----------------------------------------------------------------------
def _altitude_message(label: str, value: float, ctx: _Context) -> str | None:
    plan = ctx.plan
    if not plan.constraints.min_alt_m <= value <= plan.constraints.max_alt_m:
        return (
            f"{label} {value:.1f} m is outside plan bounds "
            f"[{plan.constraints.min_alt_m:.1f}, {plan.constraints.max_alt_m:.1f}]"
        )
    if not ctx.geofence.min_alt_m <= value <= ctx.geofence.max_alt_m:
        return (
            f"{label} {value:.1f} m is outside geofence bounds "
            f"[{ctx.geofence.min_alt_m:.1f}, {ctx.geofence.max_alt_m:.1f}]"
        )
    return None


def _check_v03(ctx: _Context) -> list[str]:
    plan = ctx.plan
    messages: list[str] = []
    message = _altitude_message("coverage altitude", plan.coverage.altitude_m, ctx)
    if message:
        messages.append(message)
    if plan.constraints.max_alt_m > ctx.geofence.max_alt_m:
        messages.append("plan max altitude exceeds the geofence ceiling")
    if plan.constraints.min_alt_m < ctx.geofence.min_alt_m:
        messages.append("plan min altitude is below the geofence floor")
    for step in plan.steps:
        for key in ("alt_m", "u", "altitude_m"):
            if key in step.params:
                message = _altitude_message(
                    f"step {step.id} {key}", float(step.params[key]), ctx
                )
                if message:
                    messages.append(message)
    for rule in plan.incident_rules:
        if rule.dispatch is None:
            continue
        drop_alt = rule.dispatch.drop_alt_m
        if not ctx.geofence.min_alt_m <= drop_alt <= ctx.geofence.max_alt_m:
            messages.append(
                f"rule {rule.id} drop altitude {drop_alt:.1f} m is outside "
                "the geofence altitude bounds"
            )
        if drop_alt > plan.coverage.altitude_m:
            messages.append(f"rule {rule.id} drop altitude exceeds the scan altitude")
    return messages


# ----------------------------------------------------------------------
# V-04 — required roles exist
# ----------------------------------------------------------------------
def _check_v04(ctx: _Context) -> list[str]:
    plan = ctx.plan
    if _is_system(plan):
        return []
    messages: list[str] = []
    actions = {step.action for step in plan.steps}
    indoor = actions & _INDOOR_ACTIONS
    outdoor = actions - _INDOOR_ACTIONS
    if outdoor and not ctx.fleet.find(role=DroneRole.ROLE_SCOUT):
        messages.append("no ROLE_SCOUT unit is registered")
    if indoor and not ctx.fleet.find(role=DroneRole.ROLE_SCOUT_INDOOR):
        messages.append("no ROLE_SCOUT_INDOOR unit is registered")
    for rule in plan.incident_rules:
        if rule.dispatch is None:
            continue
        if not ctx.fleet.find(role=rule.dispatch.required_role):
            messages.append(
                f"rule {rule.id} needs role {rule.dispatch.required_role} but none is registered"
            )
    return messages


# ----------------------------------------------------------------------
# V-05 — steps match capabilities
# ----------------------------------------------------------------------
def _check_v05(ctx: _Context) -> list[str]:
    plan = ctx.plan
    messages: list[str] = []
    actions = {step.action for step in plan.steps}
    outdoor = actions - _INDOOR_ACTIONS
    indoor = actions & _INDOOR_ACTIONS

    if outdoor:
        required = {_ACTION_SUPPORT[action] for action in outdoor if action in _ACTION_SUPPORT}
        scouts = ctx.fleet.find(role=DroneRole.ROLE_SCOUT)
        if scouts and not any(
            required <= set(entry.capabilities.supports) for entry in scouts
        ):
            messages.append(
                f"no scout supports all required commands {sorted(required)}"
            )
    if indoor:
        required = {_ACTION_SUPPORT[action] for action in indoor if action in _ACTION_SUPPORT}
        indoor_units = ctx.fleet.find(role=DroneRole.ROLE_SCOUT_INDOOR)
        if indoor_units and not any(
            required <= set(entry.capabilities.supports) for entry in indoor_units
        ):
            messages.append(
                f"no indoor scout supports all required commands {sorted(required)}"
            )

    for rule in plan.incident_rules:
        dispatch = rule.dispatch
        if dispatch is None:
            continue
        units = ctx.fleet.find(role=dispatch.required_role)
        if not units:
            continue
        capable = [
            entry
            for entry in units
            if entry.capabilities.has_payload_drop
            and entry.capabilities.has_tow_hook
            and set(entry.capabilities.supports) >= _RESCUE_SUPPORTS
        ]
        if not capable:
            messages.append(
                f"rule {rule.id}: no {dispatch.required_role} unit supports the rescue sequence"
            )
        if RescueStep.DROP_FLOTATION in dispatch.sequence and dispatch.drop_alt_m <= 0.0:
            messages.append(f"rule {rule.id}: drop altitude must be positive")
    return messages


# ----------------------------------------------------------------------
# V-06 — coverage feasibility
# ----------------------------------------------------------------------
def _check_v06(ctx: _Context) -> list[str]:
    plan = ctx.plan
    if _is_system(plan):
        return []
    scouts = ctx.fleet.find(role=DroneRole.ROLE_SCOUT)
    if not scouts:
        return ["coverage cannot be planned without a scout"]
    camera = next(
        (entry.capabilities.camera for entry in scouts if entry.capabilities.camera is not None),
        None,
    )
    if camera is None:
        return ["no scout declares a camera, so coverage cannot be computed"]
    states: list[ScoutState] = []
    for entry in scouts:
        energy = entry.capabilities.energy
        if energy is None:
            continue
        states.append(
            ScoutState(
                drone_id=entry.drone_id,
                home_enu=(entry.home[0], entry.home[1]),
                battery_pct=_battery(ctx, entry.drone_id),
                energy=energy,
                max_speed_ms=entry.capabilities.max_speed_ms,
            )
        )
    if not states:
        return ["no scout declares an energy model"]

    config = CoverageConfig(
        camera=camera,
        altitude_m=plan.coverage.altitude_m,
        overlap=plan.coverage.overlap,
        speed_ms=plan.coverage.speed_ms,
        min_scouts=plan.coverage.min_scouts,
        max_scouts=plan.coverage.max_scouts,
        margin=0.10,
        reserve_pct=20.0,
        hold_s=ctx.settings.hold_s,
        energy_safety_factor=1.2,
        sweep_step_deg=15.0,
    )
    coverage = plan_coverage(ShapelyPolygon(plan.area.polygon_enu), states, config)
    ctx.state["coverage"] = coverage
    ctx.state["coverage_config"] = config
    if coverage.feasible:
        ctx.state["coverage_path_m"] = float(coverage.total_length_m)
        ctx.state["coverage_scouts"] = float(coverage.n)
        return []
    suggestions = ", ".join(coverage.suggestions) or "reduce the area"
    return [f"coverage infeasible: {coverage.reason} ({suggestions})"]


# ----------------------------------------------------------------------
# V-07 — rescue availability
# ----------------------------------------------------------------------
def _check_v07(ctx: _Context) -> list[str]:
    dispatches = [rule for rule in ctx.plan.incident_rules if rule.dispatch is not None]
    if not dispatches:
        return []
    messages: list[str] = []
    if not ctx.shoreline.accessible_points():
        messages.append("no accessible shore point is declared in shoreline.yaml")
    for rule in dispatches:
        assert rule.dispatch is not None
        if not ctx.fleet.find(role=rule.dispatch.required_role):
            messages.append(
                f"rule {rule.id}: no unit is available for role {rule.dispatch.required_role}"
            )
    return messages


# ----------------------------------------------------------------------
# V-08 — approval level for irreversible actions
# ----------------------------------------------------------------------
def _check_v08(ctx: _Context) -> list[str]:
    plan = ctx.plan
    dispatches = [rule for rule in plan.incident_rules if rule.dispatch is not None]
    if not dispatches:
        return []
    messages: list[str] = []
    if plan.constraints.approval_level is ApprovalLevel.L0:
        messages.append("L0 plans cannot contain irreversible rescue dispatch")
    for rule in dispatches:
        assert rule.dispatch is not None
        if rule.dispatch.approval is not ApprovalRequirement.REQUIRED:
            messages.append(
                f"rule {rule.id}: payload drop and towing must require approval"
            )
    return messages


# ----------------------------------------------------------------------
# V-09 — step ordering
# ----------------------------------------------------------------------
def _check_v09(ctx: _Context) -> list[str]:
    plan = ctx.plan
    actions = [step.action for step in plan.steps]
    messages: list[str] = []
    if plan.mission_type is MissionType.STATUS_QUERY:
        if actions != [ActionType.HOLD]:
            messages.append("STATUS_QUERY must compile to exactly one HOLD step")
        return messages
    if plan.mission_type is MissionType.ABORT:
        if actions != [ActionType.RETURN_TO_LAUNCH]:
            messages.append("ABORT must compile to exactly one RETURN_TO_LAUNCH step")
        return messages

    if not actions or actions[0] is not ActionType.TAKEOFF:
        messages.append("the first step must be TAKEOFF")
    if actions.count(ActionType.TAKEOFF) != 1:
        messages.append("the plan must contain exactly one TAKEOFF")
    if ActionType.HOLD in actions:
        messages.append("HOLD is only valid in a STATUS_QUERY plan")
    if ActionType.RETURN_TO_LAUNCH not in actions:
        messages.append("the plan must end with RETURN_TO_LAUNCH")
    else:
        rtl_index = actions.index(ActionType.RETURN_TO_LAUNCH)
        after = actions[rtl_index + 1 :]
        if any(action is not ActionType.LAND for action in after):
            messages.append("only LAND may follow RETURN_TO_LAUNCH")
        if len(after) > 1:
            messages.append("at most one LAND may follow RETURN_TO_LAUNCH")
    if ActionType.LAND in actions:
        if actions.index(ActionType.LAND) != len(actions) - 1:
            messages.append("LAND must be the final step")
        if (
            ActionType.RETURN_TO_LAUNCH in actions
            and actions.index(ActionType.LAND)
            < actions.index(ActionType.RETURN_TO_LAUNCH)
        ):
            messages.append("LAND cannot precede RETURN_TO_LAUNCH")
    if plan.mission_type is MissionType.PERIMETER_RECON:
        if ActionType.ORBIT not in actions:
            messages.append("PERIMETER_RECON requires an ORBIT step")
    elif ActionType.GRID_SCAN not in actions:
        messages.append(f"{plan.mission_type} requires a GRID_SCAN step")
    return messages


# ----------------------------------------------------------------------
# V-10 — size limits
# ----------------------------------------------------------------------
def _check_v10(ctx: _Context) -> list[str]:
    plan = ctx.plan
    messages: list[str] = []
    if len(plan.steps) > 20:
        messages.append("a plan may contain at most 20 steps")
    if len(plan.incident_rules) > 10:
        messages.append("a plan may contain at most 10 incident rules")
    if len(plan.area.polygon_enu) > 256:
        messages.append("an area may contain at most 256 vertices")
    if len(plan.command_raw) > 2000:
        messages.append("command_raw exceeds 2000 characters")
    if plan.coverage.max_scouts > 10:
        messages.append("max_scouts cannot exceed 10")
    for rule in plan.incident_rules:
        if rule.dispatch is not None and len(rule.dispatch.sequence) > 4:
            messages.append(f"rule {rule.id}: rescue sequence is longer than 4 steps")
    return messages


# ----------------------------------------------------------------------
# V-11 — free-text sanitisation
# ----------------------------------------------------------------------
def _check_v11(ctx: _Context) -> list[str]:
    plan = ctx.plan
    messages: list[str] = []
    if not plan.command_raw.strip():
        messages.append("command_raw must not be blank")
    if len(plan.command_raw) > 2000:
        messages.append("command_raw is too long")
    if _CONTROL_CHARS.search(plan.command_raw):
        messages.append("command_raw contains control characters")
    lowered = plan.command_raw.lower()
    for fragment in _FORBIDDEN_TEXT:
        if fragment in lowered:
            messages.append(f"command_raw contains a forbidden prompt fence {fragment!r}")
    if not _SAFE_ID.fullmatch(plan.area.zone_id):
        messages.append("area.zone_id contains unsafe characters")
    for rule in plan.incident_rules:
        if not _SAFE_ID.fullmatch(rule.id):
            messages.append(f"incident rule id {rule.id!r} is not a safe identifier")
    return messages


# ----------------------------------------------------------------------
# V-12 — mission time against energy
# ----------------------------------------------------------------------
def _check_v12(ctx: _Context) -> list[str]:
    plan = ctx.plan
    if _is_system(plan):
        return []
    messages: list[str] = []
    margin: float | None = None
    duration = 0.0

    coverage = ctx.state.get("coverage")
    if coverage is None or not coverage.feasible:
        messages.append("coverage energy cannot be assured")
    else:
        for assignment in coverage.assignments:
            margin = (
                assignment.margin
                if margin is None
                else min(margin, assignment.margin)
            )
            if not assignment.feasible or assignment.margin < 0.0:
                messages.append(
                    f"{assignment.drone_id}: negative energy margin on its coverage chunk"
                )
        duration = (
            max(
                assignment.chunk.length_m / assignment.speed_ms
                for assignment in coverage.assignments
            )
            + ctx.settings.hold_s
        )

    rescue_config = RescueConfig()
    polygon = ShapelyPolygon(plan.area.polygon_enu)
    target = (float(polygon.centroid.x), float(polygon.centroid.y))
    for rule in plan.incident_rules:
        dispatch = rule.dispatch
        if dispatch is None:
            continue
        units = ctx.fleet.find(role=dispatch.required_role)
        candidates = [
            entry for entry in units if entry.capabilities.energy is not None
        ]
        if not candidates:
            messages.append(f"rule {rule.id}: no rescue unit with an energy model")
            continue
        entry = max(
            candidates,
            key=lambda item: (_battery(ctx, item.drone_id), item.drone_id),
        )
        unit = RescueUnit(
            drone_id=entry.drone_id,
            home_enu=(entry.home[0], entry.home[1]),
            battery_pct=_battery(ctx, entry.drone_id),
            capabilities=entry.capabilities,
            state="ARMED",
            max_speed_ms=entry.capabilities.max_speed_ms,
        )
        shore = choose_shore_point(
            target,
            ctx.shoreline,
            (0.0, 0.0),
            v_tow_ms=rescue_config.tow_speed_ms,
            geofence=ctx.geofence,
        )
        if not shore.feasible or shore.point is None:
            messages.append(f"rule {rule.id}: no shore point for the rescue energy check")
            continue
        feasibility = evaluate_rescue(
            unit,
            target_enu=target,
            shore_enu=shore.point,
            config=rescue_config,
            geofence=ctx.geofence,
            wind_ms=ctx.wind_ms,
        )
        duration += feasibility.completion_s
        margin = (
            feasibility.margin
            if margin is None
            else min(margin, feasibility.margin)
        )
        if not feasibility.feasible:
            messages.append(
                f"rule {rule.id}: rescue energy infeasible: "
                f"{explain_reasons_ar(feasibility.reasons)}"
            )

    ctx.state["duration_s"] = duration
    if margin is not None:
        ctx.state["battery_margin"] = margin
    return messages


_CHECKS: tuple[tuple[str, Any], ...] = (
    ("V-01", _check_v01),
    ("V-02", _check_v02),
    ("V-03", _check_v03),
    ("V-04", _check_v04),
    ("V-05", _check_v05),
    ("V-06", _check_v06),
    ("V-07", _check_v07),
    ("V-08", _check_v08),
    ("V-09", _check_v09),
    ("V-10", _check_v10),
    ("V-11", _check_v11),
    ("V-12", _check_v12),
)


def validate_plan(
    plan: MissionPlan | Mapping[str, Any],
    *,
    zones: ZonesConfig | None = None,
    geofence: GeofenceConfig | None = None,
    fleet: Fleet | None = None,
    shoreline: ShorelineConfig | None = None,
    settings: PlanningSettings | None = None,
    battery_pct: Mapping[str, float] | None = None,
    wind_ms: float = 0.0,
) -> PlanValidationResult:
    """Run V-01…V-12 and return every failure with its code."""
    if not isinstance(plan, MissionPlan):
        try:
            model = MissionPlan.model_validate(plan)
        except ValueError as exc:
            issue = PlanIssue("V-01", f"plan does not satisfy the MissionPlan schema: {exc}")
            return PlanValidationResult(
                plan_id="<invalid>",
                issues=(issue,),
                checked=("V-01",),
            )
    else:
        model = plan

    context = _Context(
        plan=model,
        zones=load_zones() if zones is None else zones,
        geofence=load_geofence() if geofence is None else geofence,
        fleet=load_fleet_registry() if fleet is None else fleet,
        shoreline=load_shoreline() if shoreline is None else shoreline,
        settings=PlanningSettings() if settings is None else settings,
        battery_pct={} if battery_pct is None else battery_pct,
        wind_ms=wind_ms,
    )
    issues: list[PlanIssue] = []
    checked: list[str] = []
    for code, check in _CHECKS:
        checked.append(code)
        try:
            messages = check(context)
        except Exception as exc:  # a broken check must fail closed, never pass
            messages = [f"check could not run: {exc}"]
        issues.extend(PlanIssue(code, message) for message in messages)

    metrics: dict[str, float] = {}
    for key in (
        "area_m2",
        "coverage_path_m",
        "coverage_scouts",
        "duration_s",
        "battery_margin",
    ):
        value = context.state.get(key)
        if isinstance(value, int | float):
            metrics[key] = float(value)
    return PlanValidationResult(
        plan_id=model.mission_id,
        issues=tuple(issues),
        checked=tuple(checked),
        metrics=metrics,
    )


def assert_valid_plan(
    plan: MissionPlan | Mapping[str, Any],
    **kwargs: Any,
) -> PlanValidationResult:
    """Validate and raise :class:`PlanValidationError` on the first failure."""
    result = validate_plan(plan, **kwargs)
    result.raise_for_errors()
    return result
