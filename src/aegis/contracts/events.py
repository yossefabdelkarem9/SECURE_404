"""Event envelope and the closed event-type catalogue."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from .base import SCHEMA_VERSION, Frozen, Iso8601UtcStr, UUIDv7Str

__all__ = ["Envelope", "EventType"]


class EventType(StrEnum):
    """Closed catalogue of event types carried by an :class:`Envelope`.

    Adding a value is a schema change and requires a version bump.
    """

    TELEMETRY = "TELEMETRY"
    DRONE_STATE_CHANGED = "DRONE_STATE_CHANGED"
    DETECTION_RAW = "DETECTION_RAW"
    TARGET_CANDIDATE = "TARGET_CANDIDATE"
    TARGET_CONFIRMED = "TARGET_CONFIRMED"
    TARGET_LOST = "TARGET_LOST"
    INCIDENT_OPENED = "INCIDENT_OPENED"
    DISPATCH_PROPOSED = "DISPATCH_PROPOSED"
    APPROVAL_REQUESTED = "APPROVAL_REQUESTED"
    APPROVAL_GRANTED = "APPROVAL_GRANTED"
    APPROVAL_DENIED = "APPROVAL_DENIED"
    COMMAND_SENT = "COMMAND_SENT"
    COMMAND_ACKED = "COMMAND_ACKED"
    SAFETY_VETO = "SAFETY_VETO"
    SAFETY_ACTION = "SAFETY_ACTION"
    MISSION_STATE_CHANGED = "MISSION_STATE_CHANGED"
    COVERAGE_PROGRESS = "COVERAGE_PROGRESS"
    REPORT_READY = "REPORT_READY"
    DISPATCH_GROUND_TEAM = "DISPATCH_GROUND_TEAM"


class Envelope(Frozen):
    """Common metadata wrapper for every event on the bus and in the store.

    ``event_id`` is a UUIDv7 (time-ordered), ``seq`` is monotonic per
    ``source``, and ``correlation_id`` links a command to its ack and to any
    resulting incident.  ``payload`` stays a JSON object at this layer; the
    concrete payload models are introduced by the producing layer.
    """

    schema_version: str = SCHEMA_VERSION
    event_id: UUIDv7Str
    seq: int = Field(ge=0)
    ts_utc: Iso8601UtcStr
    ts_mono: float = Field(ge=0.0)
    mission_id: str | None = Field(default=None, min_length=1)
    correlation_id: str | None = Field(default=None, min_length=1)
    source: str = Field(min_length=1)
    type: EventType
    payload: dict[str, Any]
