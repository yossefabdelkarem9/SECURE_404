"""Command acknowledgement contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from .base import Frozen

__all__ = ["Ack", "AckStatus"]


class AckStatus(StrEnum):
    """Outcome of a command sent to an adapter."""

    OK = "OK"
    REJECTED = "REJECTED"
    TIMEOUT = "TIMEOUT"


class Ack(Frozen):
    """Acknowledgement for one command, correlated by ``command_id``."""

    command_id: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    status: AckStatus
    reason: str | None = None
    ts_mono: float = Field(ge=0.0)
