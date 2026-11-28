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
from .payloads import (
    PAYLOAD_MODELS,
    ApprovalDeniedPayload,
    ApprovalGrantedPayload,
    ApprovalRequestedPayload,
    CommandAckedPayload,
    CommandSentPayload,
    CoverageProgressPayload,
    DispatchGroundTeamPayload,
    DispatchProposedPayload,
    DroneStateChangedPayload,
    IncidentOpenedPayload,
    MissionStateChangedPayload,
    NoPayload,
    ReportReadyPayload,
    SafetyActionPayload,
    SafetyVetoPayload,
    TargetCandidatePayload,
    make_envelope,
)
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
    "PAYLOAD_MODELS",
    "SCHEMA_VERSION",
    "Ack",
    "AckStatus",
    "ActionType",
    "ApprovalDeniedPayload",
    "ApprovalGrantedPayload",
    "ApprovalLevel",
    "ApprovalRequestedPayload",
    "ApprovalRequirement",
    "AreaKind",
    "AreaRef",
    "CameraSpec",
    "Capabilities",
    "CommandAckedPayload",
    "CommandSentPayload",
    "ConfirmPolicy",
    "CoverageProgressPayload",
    "CoverageSpec",
    "Detection",
    "DispatchGroundTeamPayload",
    "DispatchProposedPayload",
    "DispatchSpec",
    "DroneRole",
    "DroneStateChangedPayload",
    "EnergySpec",
    "Envelope",
    "EventType",
    "Frozen",
    "IncidentOpenedPayload",
    "IncidentRule",
    "IntentType",
    "Iso8601UtcStr",
    "MissionIntent",
    "MissionPlan",
    "MissionStateChangedPayload",
    "MissionType",
    "NoPayload",
    "OnDetection",
    "PlanArea",
    "PlanConstraints",
    "PlanStep",
    "PositionSource",
    "ReportReadyPayload",
    "RescueStep",
    "SafetyActionPayload",
    "SafetyVetoPayload",
    "ScoutAction",
    "TargetCandidatePayload",
    "TargetClass",
    "TargetEstimate",
    "Telemetry",
    "UUIDv7Str",
    "UnsupportedCapability",
    "Vec3",
    "export_schemas",
    "make_envelope",
]
