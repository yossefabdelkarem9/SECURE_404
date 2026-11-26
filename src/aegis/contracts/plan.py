"""Validated mission-plan contracts.

Every action and every rescue step is a closed enum value.  The LLM never
constructs these objects: ``PlanCompiler`` builds them deterministically and
``PlanValidator`` checks them before they reach the orchestrator.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Self

from pydantic import Field, model_validator

from .base import SCHEMA_VERSION, Frozen
from .fleet import DroneRole
from .intent import TargetClass

__all__ = [
    "ActionType",
    "ApprovalLevel",
    "ApprovalRequirement",
    "ConfirmPolicy",
    "CoverageSpec",
    "DispatchSpec",
    "IncidentRule",
    "MissionPlan",
    "MissionType",
    "PlanArea",
    "PlanConstraints",
    "PlanStep",
    "RescueStep",
    "ScoutAction",
]


class MissionType(StrEnum):
    """Closed set of executable mission types."""

    ISR_AND_SAR = "ISR_AND_SAR"
    AREA_SEARCH = "AREA_SEARCH"
    PERIMETER_RECON = "PERIMETER_RECON"
    SAR = "SAR"
    PATROL = "PATROL"
    STATUS_QUERY = "STATUS_QUERY"
    ABORT = "ABORT"


class ActionType(StrEnum):
    """Closed set of plan-step actions."""

    TAKEOFF = "TAKEOFF"
    GOTO = "GOTO"
    ORBIT = "ORBIT"
    GRID_SCAN = "GRID_SCAN"
    HOVER_AND_TRACK = "HOVER_AND_TRACK"
    RETURN_TO_LAUNCH = "RETURN_TO_LAUNCH"
    LAND = "LAND"
    HOLD = "HOLD"
    PREFLIGHT_BENCH = "PREFLIGHT_BENCH"
    TETHERED_HOVER = "TETHERED_HOVER"
    VISUAL_YAW_SEARCH = "VISUAL_YAW_SEARCH"
    VISUAL_CENTERING = "VISUAL_CENTERING"
    CAPTURE_EVENT = "CAPTURE_EVENT"


class RescueStep(StrEnum):
    """Closed, ordered vocabulary for an irreversible rescue sequence."""

    FLY_TO_TARGET = "FLY_TO_TARGET"
    DROP_FLOTATION = "DROP_FLOTATION"
    TOW_TO_SHORE = "TOW_TO_SHORE"
    RELEASE_LINE = "RELEASE_LINE"


class ScoutAction(StrEnum):
    """What the confirming scout does while a rescue is dispatched."""

    HOVER_AND_TRACK = "HOVER_AND_TRACK"
    ORBIT = "ORBIT"
    ALERT_ONLY = "ALERT_ONLY"


class ApprovalLevel(StrEnum):
    """Autonomy level attached to a plan."""

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"


class ApprovalRequirement(StrEnum):
    """Whether an incident action requires explicit commander approval."""

    REQUIRED = "REQUIRED"
    NOT_REQUIRED = "NOT_REQUIRED"


class PlanArea(Frozen):
    """Zone resolved from the gazetteer plus its ENU polygon.

    ``polygon_enu`` is produced by ``PlanCompiler`` from ``zones.yaml`` (or a
    commander-drawn polygon), never by the LLM.
    """

    zone_id: str = Field(min_length=1)
    polygon_enu: list[tuple[float, float]] = Field(min_length=3)

    @model_validator(mode="after")
    def _validate_polygon(self) -> Self:
        if len(set(self.polygon_enu)) < 3:
            raise ValueError("polygon_enu must contain at least three distinct vertices")
        return self


class PlanConstraints(Frozen):
    """Hard limits the plan must respect."""

    min_alt_m: float = Field(ge=0.0)
    max_alt_m: float = Field(gt=0.0)
    geofence: str = Field(min_length=1)
    approval_level: ApprovalLevel

    @model_validator(mode="after")
    def _validate_altitudes(self) -> Self:
        if self.min_alt_m > self.max_alt_m:
            raise ValueError("min_alt_m cannot exceed max_alt_m")
        return self


class CoverageSpec(Frozen):
    """Coverage parameters consumed by ``CoveragePlanner``."""

    altitude_m: float = Field(gt=0.0)
    overlap: float = Field(ge=0.0, lt=1.0)
    speed_ms: float = Field(gt=0.0)
    min_scouts: int = Field(default=1, ge=1)
    max_scouts: int = Field(default=3, ge=1)

    @model_validator(mode="after")
    def _validate_scout_bounds(self) -> Self:
        if self.min_scouts > self.max_scouts:
            raise ValueError("min_scouts cannot exceed max_scouts")
        return self


class PlanStep(Frozen):
    """One executable step. ``params`` are action-specific and validated later."""

    id: int = Field(ge=1)
    action: ActionType
    params: dict[str, Any] = Field(default_factory=dict)


class ConfirmPolicy(Frozen):
    """N-of-M confirmation policy for a target class."""

    min_conf: float = Field(ge=0.0, le=1.0)
    n_of_m: tuple[int, int]
    max_sigma_m: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _validate_n_of_m(self) -> Self:
        n, m = self.n_of_m
        if n < 1 or m < n:
            raise ValueError("n_of_m must satisfy 1 <= n <= m")
        return self


class DispatchSpec(Frozen):
    """Rescue dispatch recipe for one incident rule."""

    required_role: DroneRole
    sequence: list[RescueStep] = Field(min_length=1)
    drop_alt_m: float = Field(gt=0.0)
    approval: ApprovalRequirement

    @model_validator(mode="after")
    def _validate_sequence(self) -> Self:
        if len(self.sequence) != len(set(self.sequence)):
            raise ValueError("dispatch sequence cannot repeat a step")
        return self


class IncidentRule(Frozen):
    """Maps a confirmed target class to scout behaviour and rescue dispatch."""

    id: str = Field(min_length=1)
    target_class: TargetClass
    confirm: ConfirmPolicy
    scout_action: ScoutAction
    dispatch: DispatchSpec | None = None
    notify: list[str] = Field(default_factory=list)


class MissionPlan(Frozen):
    """Deterministically compiled, validated mission plan.

    ``steps`` is capped at 20 entries (validator V-10).  Step ids and incident
    rule ids must be unique; ordering constraints (takeoff first, RTL last)
    are enforced by ``PlanValidator``, not by this structural contract.
    """

    schema_version: str = SCHEMA_VERSION
    mission_id: str = Field(min_length=1)
    command_raw: str = Field(min_length=1)
    mission_type: MissionType
    area: PlanArea
    constraints: PlanConstraints
    coverage: CoverageSpec
    steps: list[PlanStep] = Field(min_length=1, max_length=20)
    incident_rules: list[IncidentRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> Self:
        step_ids = [step.id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("step ids must be unique")
        rule_ids = [rule.id for rule in self.incident_rules]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("incident rule ids must be unique")
        return self
