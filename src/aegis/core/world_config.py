"""World configuration: zones, geofence and shoreline (spec §4.5, §6.4).

These are the static facts the planner and the safety supervisor must agree
on.  They are loaded once at startup and validated:

- **zones** — the gazetteer the LLM may name (never coordinates).
- **geofence** — the hard airspace boundary and altitude band (rule S-01).
- **shoreline** — where rescue units may actually be handed over, including
  access points explicitly marked unusable.

Geometry stays in local ENU metres.  No latitude/longitude appears here:
the single ENU↔geodetic conversion belongs to the mavlink adapter (§3.3).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Self

from pydantic import Field, model_validator

from aegis.contracts import Frozen

from .yaml_io import YamlConfigError, read_yaml_mapping

__all__ = [
    "AccessPoint",
    "GeofenceConfig",
    "ShorelineConfig",
    "WorldConfig",
    "WorldConfigError",
    "ZoneDef",
    "ZonesConfig",
    "load_geofence",
    "load_shoreline",
    "load_world_config",
    "load_zones",
    "point_in_polygon",
]

Point = tuple[float, float]


class WorldConfigError(YamlConfigError):
    """Raised when a world-config file is structurally invalid."""


class ZoneDef(Frozen):
    """One named search area as an ENU polygon."""

    zone_id: str = Field(min_length=1)
    description: str | None = None
    polygon_enu: list[Point] = Field(min_length=3)

    @model_validator(mode="after")
    def _validate_polygon(self) -> Self:
        if len(set(self.polygon_enu)) < 3:
            raise ValueError("polygon_enu needs at least three distinct vertices")
        return self


class ZonesConfig(Frozen):
    """The whole gazetteer."""

    zones: dict[str, ZoneDef] = Field(min_length=1)

    def get(self, zone_id: str) -> ZoneDef | None:
        """Return the zone or ``None``."""
        return self.zones.get(zone_id)


class GeofenceConfig(Frozen):
    """Hard airspace limits enforced by rule S-01."""

    boundary_enu: list[Point] = Field(min_length=3)
    min_alt_m: float = Field(default=0.0, ge=0.0)
    max_alt_m: float = Field(gt=0.0)
    max_distance_from_home_m: float | None = Field(default=None, gt=0.0)

    @model_validator(mode="after")
    def _validate_limits(self) -> Self:
        if len(set(self.boundary_enu)) < 3:
            raise ValueError("boundary_enu needs at least three distinct vertices")
        if self.min_alt_m > self.max_alt_m:
            raise ValueError("min_alt_m cannot exceed max_alt_m")
        return self

    def contains_horizontal(self, east: float, north: float) -> bool:
        """Whether a horizontal ENU point is inside the boundary."""
        return point_in_polygon((east, north), self.boundary_enu)

    def contains_3d(self, east: float, north: float, up: float) -> bool:
        """Whether an ENU point is inside the boundary and the altitude band."""
        return (
            self.contains_horizontal(east, north)
            and self.min_alt_m <= up <= self.max_alt_m
        )


class AccessPoint(Frozen):
    """A land hand-over point for ground rescue teams."""

    id: str = Field(min_length=1)
    enu: Point
    access: bool
    note: str | None = None


class ShorelineConfig(Frozen):
    """Coastline polyline plus the access points a rescue may target."""

    points_enu: list[Point] = Field(min_length=2)
    access_points: list[AccessPoint] = Field(default_factory=list)
    water_side: str | None = None

    def accessible_points(self) -> list[AccessPoint]:
        """Return only the points marked ``access: true``."""
        return [point for point in self.access_points if point.access]

    def nearest_accessible(
        self,
        east: float,
        north: float,
    ) -> AccessPoint | None:
        """Nearest usable access point to an ENU position."""
        candidates = self.accessible_points()
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda point: math.dist(point.enu, (east, north)),
        )


class WorldConfig(Frozen):
    """Zones + geofence + shoreline, validated together."""

    zones: ZonesConfig
    geofence: GeofenceConfig
    shoreline: ShorelineConfig


def point_in_polygon(point: Point, polygon: Sequence[Point]) -> bool:
    """Even-odd ray casting on the horizontal ENU plane.

    Points exactly on an edge are unspecified by design: the geofence is
    checked with a small margin elsewhere, and determinism matters more than
    edge semantics here.
    """
    x, y = point
    inside = False
    count = len(polygon)
    for index in range(count):
        x1, y1 = polygon[index]
        x2, y2 = polygon[(index + 1) % count]
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
    return inside


def _read(path: str | Path) -> dict[str, Any]:
    """Read a world-config file, normalising read errors to ``WorldConfigError``."""
    try:
        return read_yaml_mapping(path)
    except YamlConfigError as exc:
        raise WorldConfigError(str(exc)) from exc


def load_zones(path: str | Path = "config/zones.yaml") -> ZonesConfig:
    """Load and validate ``zones.yaml``."""
    data = _read(path)
    raw_zones = data.get("zones")
    if not isinstance(raw_zones, dict) or not raw_zones:
        raise WorldConfigError(f"{path}: expected a non-empty 'zones' mapping")
    zones: dict[str, ZoneDef] = {}
    for zone_id, payload in raw_zones.items():
        if not isinstance(payload, dict):
            raise WorldConfigError(f"{path}: zone {zone_id!r} must be a mapping")
        try:
            zones[str(zone_id)] = ZoneDef.model_validate(
                {**payload, "zone_id": str(zone_id)}
            )
        except ValueError as exc:
            raise WorldConfigError(f"{path}: invalid zone {zone_id!r}: {exc}") from exc
    return ZonesConfig(zones=zones)


def load_geofence(path: str | Path = "config/geofence.yaml") -> GeofenceConfig:
    """Load and validate ``geofence.yaml``."""
    data = _read(path)
    payload = data.get("geofence", data)
    if not isinstance(payload, dict):
        raise WorldConfigError(f"{path}: 'geofence' must be a mapping")
    try:
        return GeofenceConfig.model_validate(payload)
    except ValueError as exc:
        raise WorldConfigError(f"{path}: invalid geofence: {exc}") from exc


def load_shoreline(path: str | Path = "config/shoreline.yaml") -> ShorelineConfig:
    """Load and validate ``shoreline.yaml``."""
    data = _read(path)
    payload = data.get("shoreline", data)
    if not isinstance(payload, dict):
        raise WorldConfigError(f"{path}: 'shoreline' must be a mapping")
    try:
        return ShorelineConfig.model_validate(payload)
    except ValueError as exc:
        raise WorldConfigError(f"{path}: invalid shoreline: {exc}") from exc


def load_world_config(
    *,
    zones_path: str | Path = "config/zones.yaml",
    geofence_path: str | Path = "config/geofence.yaml",
    shoreline_path: str | Path = "config/shoreline.yaml",
) -> WorldConfig:
    """Load the three world files as one validated bundle."""
    return WorldConfig(
        zones=load_zones(zones_path),
        geofence=load_geofence(geofence_path),
        shoreline=load_shoreline(shoreline_path),
    )
