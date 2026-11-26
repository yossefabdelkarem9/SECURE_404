"""Shared primitives for every AEGIS data contract.

All contracts inherit :class:`Frozen`, which makes them immutable
(``frozen=True``), closed-world (``extra="forbid"``) and free of NaN/Inf
values.  This is the single place where the global contract policy lives.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict

SCHEMA_VERSION = "3.0"
"""Current contract schema version. Breaking changes must bump this value."""


class Frozen(BaseModel):
    """Immutable, closed-world Pydantic v2 base model.

    - ``frozen=True``: attribute assignment raises ``ValidationError``.
    - ``extra="forbid"``: unknown fields are rejected instead of silently
      ignored, which catches typos and schema drift at the boundary.
    - ``allow_inf_nan=False``: NaN/Inf are invalid in every numeric field.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
    )


def _validate_uuid7(value: str) -> str:
    """Return ``value`` unchanged if it is a canonical UUIDv7 string."""
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ValueError("event_id must be a valid UUID string") from exc
    if parsed.version != 7:
        raise ValueError("event_id must be a UUIDv7 (version nibble 7)")
    return value


def _validate_iso8601_utc(value: str) -> str:
    """Return ``value`` unchanged if it is an ISO-8601 UTC timestamp."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("ts_utc must be a valid ISO-8601 timestamp") from exc
    if parsed.utcoffset() != timedelta(0):
        raise ValueError("ts_utc must be UTC (offset +00:00 or Z)")
    return value


UUIDv7Str = Annotated[str, AfterValidator(_validate_uuid7)]
"""String constrained to a UUIDv7 value (used for event ids)."""

Iso8601UtcStr = Annotated[str, AfterValidator(_validate_iso8601_utc)]
"""String constrained to an ISO-8601 timestamp with a UTC offset."""

__all__ = [
    "SCHEMA_VERSION",
    "Frozen",
    "Iso8601UtcStr",
    "UUIDv7Str",
]
