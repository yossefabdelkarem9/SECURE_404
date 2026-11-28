"""Typed payload contracts for every :class:`~aegis.contracts.events.EventType` (A4)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import ConfigDict, Field

from .base import Frozen, Iso8601UtcStr, UUIDv7Str
from .events import Envelope, EventType
from .geometry import Vec3
from .perception import Detection, TargetEstimate
from .telemetry import Telemetry

__all__ = [
    "PAYLOAD_MODELS",
    "ApprovalDeniedPayload",
    "ApprovalGrantedPayload",
    "ApprovalRequestedPayload",
    "CommandAckedPayload",
    "CommandSentPayload",
    "CoverageProgressPayload",
    "DispatchGroundTeamPayload",
    "DispatchProposedPayload",
    "DroneStateChangedPayload",
    "IncidentOpenedPayload",
    "MissionStateChangedPayload",
    "NoPayload",
    "ReportReadyPayload",
    "SafetyActionPayload",
    "SafetyVetoPayload",
    "TargetCandidatePayload",
    "make_envelope",
]


class NoPayload(Frozen):
    """Explicit empty payload for events that carry no body."""


class DroneStateChangedPayload(Frozen):
    """Payload for ``DRONE_STATE_CHANGED``."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    drone_id: str = Field(min_length=1)
    from_state: str = Field(alias="from", min_length=1)
    to_state: str = Field(alias="to", min_length=1)
    reason: str | None = None
    mission_id: str | None = None


class TargetCandidatePayload(Frozen):
    """Payload for ``TARGET_CANDIDATE`` (tracker estimate or incident drift update)."""

    target_id: str = Field(min_length=1)
    cls: str = Field(min_length=1)
    pos_enu: Vec3
    vel_enu: Vec3 | None = None
    sigma_m: float = Field(ge=0.0)
    hits: int | None = Field(default=None, ge=0)
    window: int | None = Field(default=None, ge=1)
    confirmed: bool = False
    last_seen: float = Field(ge=0.0)
    reporters: list[str] = Field(default_factory=list)
    snapshot_path: str | None = None
    incident_id: str | None = None
    source: str | None = None


class IncidentOpenedPayload(Frozen):
    """Payload for ``INCIDENT_OPENED``."""

    incident_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    cls: str | None = None
    pos_enu: Vec3 | None = None
    sigma_m: float | None = Field(default=None, ge=0.0)
    scout_id: str | None = None
    rescue_id: str | None = None
    reporters: list[str] = Field(default_factory=list)
    status: str | None = None


class DispatchProposedPayload(Frozen):
    """Payload for ``DISPATCH_PROPOSED``."""

    incident_id: str = Field(min_length=1)
    target_id: str | None = None
    rescue_id: str = Field(min_length=1)
    shore_enu: tuple[float, float, float] | Vec3 | None = None
    access_id: str | None = None
    eta_s: float | None = Field(default=None, ge=0.0)
    energy_margin: float | None = None
    feasible: bool = True
    reasons: list[str] = Field(default_factory=list)


class ApprovalRequestedPayload(Frozen):
    """Payload for ``APPROVAL_REQUESTED``."""

    request_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    drone_id: str | None = None
    approval_level: str | None = None
    reason: str | None = None
    expires_ts_mono: float | None = Field(default=None, ge=0.0)


class ApprovalGrantedPayload(Frozen):
    """Payload for ``APPROVAL_GRANTED``."""

    request_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    drone_id: str | None = None
    token_id: str | None = None


class ApprovalDeniedPayload(Frozen):
    """Payload for ``APPROVAL_DENIED``."""

    request_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    drone_id: str | None = None
    reason: str | None = None


class CommandSentPayload(Frozen):
    """Payload for ``COMMAND_SENT``."""

    command_id: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    attempt: int | None = Field(default=None, ge=1)
    max_attempts: int | None = Field(default=None, ge=1)


class CommandAckedPayload(Frozen):
    """Payload for ``COMMAND_ACKED``."""

    command_id: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    status: str = Field(min_length=1)
    reason: str | None = None
    attempt: int | None = Field(default=None, ge=1)


class SafetyVetoPayload(Frozen):
    """Payload for ``SAFETY_VETO``."""

    rule: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    command_id: str | None = None
    drone_id: str | None = None
    action: str | None = None


class SafetyActionPayload(Frozen):
    """Payload for ``SAFETY_ACTION``."""

    rule: str = Field(min_length=1)
    action: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    drone_id: str | None = None
    command_id: str | None = None
    ts_mono: float | None = Field(default=None, ge=0.0)
    details: dict[str, Any] = Field(default_factory=dict)


class MissionStateChangedPayload(Frozen):
    """Payload for ``MISSION_STATE_CHANGED``."""

    mission_id: str | None = None
    state: str = Field(min_length=1)
    planned_steps: int | None = Field(default=None, ge=0)
    executed_steps: int | None = Field(default=None, ge=0)
    reason: str | None = None
    coverage_complete: bool | None = None
    scouts: int | None = Field(default=None, ge=0)
    reassignments: int | None = Field(default=None, ge=0)
    waypoints_flown: int | None = Field(default=None, ge=0)
    waypoints_total: int | None = Field(default=None, ge=0)


class CoverageProgressPayload(Frozen):
    """Payload for ``COVERAGE_PROGRESS``."""

    mission_id: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    state: str = Field(min_length=1)
    waypoint_index: int | None = Field(default=None, ge=0)
    waypoints_total: int | None = Field(default=None, ge=0)
    percent: float | None = Field(default=None, ge=0.0, le=100.0)
    waypoints: int | None = Field(default=None, ge=0)
    reassigned_from: str | None = None
    reason: str | None = None


class ReportReadyPayload(Frozen):
    """Payload for ``REPORT_READY``."""

    mission_id: str = Field(min_length=1)
    report_path: str = Field(min_length=1)
    formats: list[str] = Field(default_factory=list)
    incidents_total: int = Field(default=0, ge=0)


class DispatchGroundTeamPayload(Frozen):
    """Payload for ``DISPATCH_GROUND_TEAM``."""

    incident_id: str = Field(min_length=1)
    target_id: str | None = None
    pos_enu: tuple[float, float, float] | Vec3 | None = None
    reasons: list[str] = Field(default_factory=list)
    message_ar: str | None = None


PAYLOAD_MODELS: dict[EventType, type[Frozen]] = {
    EventType.TELEMETRY: Telemetry,
    EventType.DRONE_STATE_CHANGED: DroneStateChangedPayload,
    EventType.DETECTION_RAW: Detection,
    EventType.TARGET_CANDIDATE: TargetCandidatePayload,
    EventType.TARGET_CONFIRMED: TargetEstimate,
    EventType.TARGET_LOST: TargetEstimate,
    EventType.INCIDENT_OPENED: IncidentOpenedPayload,
    EventType.DISPATCH_PROPOSED: DispatchProposedPayload,
    EventType.APPROVAL_REQUESTED: ApprovalRequestedPayload,
    EventType.APPROVAL_GRANTED: ApprovalGrantedPayload,
    EventType.APPROVAL_DENIED: ApprovalDeniedPayload,
    EventType.COMMAND_SENT: CommandSentPayload,
    EventType.COMMAND_ACKED: CommandAckedPayload,
    EventType.SAFETY_VETO: SafetyVetoPayload,
    EventType.SAFETY_ACTION: SafetyActionPayload,
    EventType.MISSION_STATE_CHANGED: MissionStateChangedPayload,
    EventType.COVERAGE_PROGRESS: CoverageProgressPayload,
    EventType.REPORT_READY: ReportReadyPayload,
    EventType.DISPATCH_GROUND_TEAM: DispatchGroundTeamPayload,
}
"""Exact Pydantic payload model for every :class:`EventType`."""


def make_envelope(
    *,
    event_id: UUIDv7Str,
    seq: int,
    ts_utc: Iso8601UtcStr,
    ts_mono: float,
    source: str,
    event_type: EventType,
    payload: Frozen | Mapping[str, Any],
    mission_id: str | None = None,
    correlation_id: str | None = None,
) -> Envelope:
    """Validate ``payload`` against :data:`PAYLOAD_MODELS` and build an :class:`Envelope`."""
    model = PAYLOAD_MODELS[event_type]
    if isinstance(payload, model):
        validated = payload
    elif isinstance(payload, Frozen):
        validated = model.model_validate(payload.model_dump(by_alias=True))
    else:
        validated = model.model_validate(dict(payload))
    return Envelope(
        event_id=event_id,
        seq=seq,
        ts_utc=ts_utc,
        ts_mono=ts_mono,
        mission_id=mission_id,
        correlation_id=correlation_id,
        source=source,
        type=event_type,
        payload=validated.model_dump(mode="json", by_alias=True, exclude_none=True),
    )
