"""World-frame geometry contracts (local ENU only)."""

from __future__ import annotations

from .base import Frozen

__all__ = ["Vec3"]


class Vec3(Frozen):
    """A vector in the local ENU world frame, in metres.

    ``e`` is East, ``n`` is North and ``u`` is Up.  This is the only
    world-frame representation used outside ``mavlink_adapter``; NED must
    never appear in contracts or domain code.
    """

    e: float
    n: float
    u: float
