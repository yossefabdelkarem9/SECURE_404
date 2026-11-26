"""Strict Pydantic v2 contracts shared by every AEGIS layer.

Import from this package (``from aegis.contracts import MissionPlan``) rather
than from the individual modules so the public surface stays stable.
"""

from __future__ import annotations

from .base import SCHEMA_VERSION, Frozen, Iso8601UtcStr, UUIDv7Str
from .capabilities import CameraSpec, Capabilities, EnergySpec, PositionSource
from .commands import Ack, AckStatus
from .errors import UnsupportedCapability
from .events import Envelope, EventType
from .export import CONTRACT_MODELS, export_schemas
from .fleet import DroneRole
from .geometry import Vec3
from .intent import AreaKind, AreaRef, IntentType, MissionIntent, OnDetection, TargetClass
from .perception import Detection, TargetEstimate
from .plan import (
    ActionType,
    ApprovalLevel,
    ApprovalRequirement,
    ConfirmPolicy,
    CoverageSpec,
    DispatchSpec,
    IncidentRule,
    MissionPlan,
    MissionType,
    PlanArea,
    PlanConstraints,
    PlanStep,
    RescueStep,
    ScoutAction,
)
from .telemetry import Telemetry

__all__ = [
    "CONTRACT_MODELS",
    "SCHEMA_VERSION",
    "Ack",
    "AckStatus",
    "ActionType",
    "ApprovalLevel",
    "ApprovalRequirement",
    "AreaKind",
    "AreaRef",
    "CameraSpec",
    "Capabilities",
    "ConfirmPolicy",
    "CoverageSpec",
    "Detection",
    "DispatchSpec",
    "DroneRole",
    "EnergySpec",
    "Envelope",
    "EventType",
    "Frozen",
    "IncidentRule",
    "IntentType",
    "Iso8601UtcStr",
    "MissionIntent",
    "MissionPlan",
    "MissionType",
    "OnDetection",
    "PlanArea",
    "PlanConstraints",
    "PlanStep",
    "PositionSource",
    "RescueStep",
    "ScoutAction",
    "TargetClass",
    "TargetEstimate",
    "Telemetry",
    "UUIDv7Str",
    "UnsupportedCapability",
    "Vec3",
    "export_schemas",
]
