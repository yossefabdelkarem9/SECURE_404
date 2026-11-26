"""LLM-facing intent contracts.

The language model may only produce a :class:`MissionIntent`.  It contains a
zone *name* and categorical choices, never coordinates, altitudes, speeds or
any other operational number.  ``PlanCompiler`` turns this into a
``MissionPlan`` deterministically.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from .base import Frozen

__all__ = [
    "AreaKind",
    "AreaRef",
    "IntentType",
    "MissionIntent",
    "OnDetection",
    "TargetClass",
]


class AreaKind(StrEnum):
    """How the operator referred to the search area."""

    NAMED_ZONE = "named_zone"
    DRAWN = "drawn"
    UNSPECIFIED = "unspecified"


class IntentType(StrEnum):
    """High-level mission intent recognised from the operator command."""

    AREA_SEARCH = "AREA_SEARCH"
    PERIMETER_RECON = "PERIMETER_RECON"
    SAR = "SAR"
    PATROL = "PATROL"
    STATUS_QUERY = "STATUS_QUERY"
    ABORT = "ABORT"


class OnDetection(StrEnum):
    """Reaction requested by the operator when a target is confirmed."""

    ALERT_ONLY = "ALERT_ONLY"
    TRACK = "TRACK"
    DISPATCH_RESCUE = "DISPATCH_RESCUE"


class TargetClass(StrEnum):
    """Closed set of civilian target classes."""

    DROWNING_PERSON = "drowning_person"
    PERSON = "person"
    VEHICLE = "vehicle"
    BOAT = "boat"
    BUILDING = "building"


class AreaRef(Frozen):
    """Reference to an area by name from the gazetteer, never by coordinates."""

    kind: AreaKind
    name: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _named_zone_requires_name(self) -> Self:
        if self.kind is AreaKind.NAMED_ZONE and self.name is None:
            raise ValueError("kind='named_zone' requires a gazetteer name")
        return self


class MissionIntent(Frozen):
    """Small, coordinate-free intent produced by the LLM provider.

    ``clarification`` is set when the command is incomplete; the UI then asks
    the commander instead of guessing an area.
    """

    intent: IntentType
    area: AreaRef
    targets: list[TargetClass] = Field(default_factory=list)
    on_detection: OnDetection = OnDetection.ALERT_ONLY
    want_report: bool = True
    clarification: str | None = None
