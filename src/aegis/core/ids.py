"""Deterministic UUIDv7 identifiers.

Every ``Envelope.event_id`` must be a UUIDv7 (contract §4.1).  UUIDv7 is
time-ordered, which keeps the event log sortable, but ``uuid.uuid4()`` is
random and would make two runs of the same scenario differ byte for byte.
This module therefore derives ids from the injected
:class:`~aegis.core.clock.Clock` plus a per-producer tag and a monotonic
counter.

Layout (RFC 9562)::

    48 bits  unix_ts_ms
     4 bits  version = 7
    12 bits  rand_a   <- producer tag (low 12 bits)
     2 bits  variant  = 0b10
    62 bits  rand_b   <- producer tag (high 2 bits) + counter (60 bits)

The tag separates concurrent producers (adapter, runner, …) so two events
created in the same virtual millisecond can never collide, while the counter
keeps ids strictly increasing per producer.
"""

from __future__ import annotations

import hashlib

from .clock import Clock

__all__ = ["Uuid7Factory"]

_TAG_MASK = 0x3FFF
_COUNTER_MASK = (1 << 60) - 1
_TS_MASK = (1 << 48) - 1
_RAND_B_MASK = (1 << 48) - 1


def _tag_value(tag: str) -> int:
    """Derive a stable 14-bit producer tag from its name.

    ``hash()`` is salted per process, so it cannot be used here: the digest
    must be identical in every run.  ``blake2b`` is deterministic.
    """
    digest = hashlib.blake2b(tag.encode("utf-8"), digest_size=2).digest()
    return int.from_bytes(digest, "big") & _TAG_MASK


class Uuid7Factory:
    """Generate reproducible UUIDv7 strings for one producer."""

    def __init__(self, clock: Clock, *, tag: str = "aegis") -> None:
        if not tag:
            raise ValueError("tag must be a non-empty string")
        self._clock = clock
        self._tag = _tag_value(tag)
        self._counter = 0

    def new(self) -> str:
        """Return the next UUIDv7 for this producer."""
        self._counter = (self._counter + 1) & _COUNTER_MASK

        timestamp_ms = int(self._clock.now_utc().timestamp() * 1000) & _TS_MASK
        rand_a = self._tag & 0xFFF
        rand_b = ((self._tag >> 12) << 60) | self._counter

        variant_and_high = 0b10 << 2 | ((rand_b >> 60) & 0x3)
        return (
            f"{timestamp_ms:012x}"[:8]
            + "-"
            + f"{timestamp_ms:012x}"[8:]
            + f"-7{rand_a:03x}"
            + f"-{variant_and_high:x}{(rand_b >> 48) & 0xFFF:03x}"
            + f"-{rand_b & _RAND_B_MASK:012x}"
        )
