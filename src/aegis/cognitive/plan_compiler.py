"""Deterministic ``MissionIntent`` → ``MissionPlan`` compiler (spec §7.14).

The language model never produces coordinates.  It names a zone from
``zones.yaml`` (or asks the commander to draw one), and this module turns that
name into the ENU polygon, the altitudes, the speeds, the scan template and
the incident rules — all from configuration, never from the model.

Templates are fixed per intent:

======================  ==========================================
intent                  steps
======================  ==========================================
``AREA_SEARCH``         TAKEOFF → GRID_SCAN → RTL → LAND
``SAR`` / ``ISR_AND_SAR``  same scan template + rescue incident rule
``PATROL``              TAKEOFF → GRID_SCAN → RTL → LAND
``PERIMETER_RECON``     TAKEOFF → ORBIT (polygon centroid) → RTL → LAND
``STATUS_QUERY``        HOLD (one step, no takeoff)
``ABORT``               RETURN_TO_LAUNCH (one step)
======================  ==========================================

An intent carrying ``clarification`` is *not* a plan: compiling it raises
:class:`PlanCompilationError` so an incomplete sentence can never silently
become a mission.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import Polygon as ShapelyPolygon

from aegis.contracts import (
    ActionType,
    ApprovalLevel,
    ApprovalRequirement,
    AreaKind,
    ConfirmPolicy,
    CoverageSpec,
    DispatchSpec,
    DroneRole,
    IncidentRule,
    IntentType,
    MissionIntent,
    MissionPlan,
    MissionType,
    PlanArea,
    PlanConstraints,
    PlanStep,
    RescueStep,
    ScoutAction,
    TargetClass,
)
from aegis.core import Fleet, ZonesConfig, load_fleet_registry, load_zones
from aegis.core.yaml_io import read_yaml_mapping

__all__ = [
    "DEFAULT_SETTINGS_PATH",
    "PlanCompilationError",
    "PlanCompiler",
    "PlanningSettings",
    "compile_plan",
    "load_planning_settings",
]

DEFAULT_SETTINGS_PATH = Path("config/system_settings.yaml")

_SYSTEM_ZONE_ID = "SYSTEM"
_DRAWN_ZONE_ID = "DRAWN"
_MAX_POLYGON_VERTICES = 256


class PlanCompilationError(ValueError):
    """The intent cannot be turned into a plan without guessing."""


@dataclass(frozen=True, slots=True)
class PlanningSettings:
    """Numbers the compiler uses for every plan (``planning:`` block).

    Defaults match ``config/system_settings.yaml``.  The compiler never reads
    a number from the intent; it only reads these values.
    """

    min_alt_m: float = 10.0
    max_alt_m: float = 60.0
    coverage_altitude_m: float = 25.0
    coverage_overlap: float = 0.2
    coverage_speed_ms: float = 5.0
    min_scouts: int = 1
    max_scouts: int = 3
    max_area_m2: float = 250_000.0
    drop_alt_m: float = 3.0
    hold_s: float = 30.0
    confirm_n: int = 5
    confirm_m: int = 8
    confirm_min_conf: float = 0.8
    confirm_max_sigma_m: float = 3.0
    approval_level: ApprovalLevel = ApprovalLevel.L1
    geofence_name: str = "default"
    system_area_m: float = 20.0
    orbit_radius_fraction: float = 0.8

    def __post_init__(self) -> None:
        if self.min_alt_m < 0.0:
            raise ValueError("min_alt_m cannot be negative")
        if self.max_alt_m <= 0.0 or self.min_alt_m > self.max_alt_m:
            raise ValueError("max_alt_m must be positive and >= min_alt_m")
        if not self.min_alt_m <= self.coverage_altitude_m <= self.max_alt_m:
            raise ValueError("coverage_altitude_m must be within [min_alt_m, max_alt_m]")
        if not 0.0 <= self.coverage_overlap < 1.0:
            raise ValueError("coverage_overlap must be in [0, 1)")
        if self.coverage_speed_ms <= 0.0:
            raise ValueError("coverage_speed_ms must be positive")
        if self.min_scouts < 1 or self.min_scouts > self.max_scouts:
            raise ValueError("need 1 <= min_scouts <= max_scouts")
        if self.max_area_m2 <= 0.0:
            raise ValueError("max_area_m2 must be positive")
        if self.drop_alt_m <= 0.0:
            raise ValueError("drop_alt_m must be positive")
        if self.hold_s < 0.0:
            raise ValueError("hold_s cannot be negative")
        if self.confirm_n < 1 or self.confirm_n > self.confirm_m:
            raise ValueError("need 1 <= confirm_n <= confirm_m")
        if not 0.0 <= self.confirm_min_conf <= 1.0:
            raise ValueError("confirm_min_conf must be in [0, 1]")
        if self.confirm_max_sigma_m <= 0.0:
            raise ValueError("confirm_max_sigma_m must be positive")
        if self.system_area_m <= 0.0:
            raise ValueError("system_area_m must be positive")
        if not 0.0 < self.orbit_radius_fraction <= 1.0:
            raise ValueError("orbit_radius_fraction must be in (0, 1]")


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def load_planning_settings(
    path: str | Path = DEFAULT_SETTINGS_PATH,
) -> PlanningSettings:
    """Read ``planning:`` and ``perception.confirm`` from system settings.

    A missing file or missing block yields the documented defaults, so the
    compiler is usable from tests and notebooks without a full settings file.
    """
    try:
        raw = read_yaml_mapping(path)
    except FileNotFoundError:
        return PlanningSettings()

    planning = _mapping(raw.get("planning"))
    confirm = _mapping(_mapping(raw.get("perception")).get("confirm"))

    defaults = PlanningSettings()
    data: dict[str, Any] = {
        "min_alt_m": planning.get("min_alt_m", defaults.min_alt_m),
        "max_alt_m": planning.get("max_alt_m", defaults.max_alt_m),
        "coverage_altitude_m": planning.get(
            "coverage_altitude_m", defaults.coverage_altitude_m
        ),
        "coverage_overlap": planning.get("coverage_overlap", defaults.coverage_overlap),
        "coverage_speed_ms": planning.get(
            "coverage_speed_ms", defaults.coverage_speed_ms
        ),
        "min_scouts": planning.get("min_scouts", defaults.min_scouts),
        "max_scouts": planning.get("max_scouts", defaults.max_scouts),
        "max_area_m2": planning.get("max_area_m2", defaults.max_area_m2),
        "drop_alt_m": planning.get("drop_alt_m", defaults.drop_alt_m),
        "hold_s": planning.get("hold_s", defaults.hold_s),
        "confirm_n": confirm.get("n", planning.get("confirm_n", defaults.confirm_n)),
        "confirm_m": confirm.get("m", planning.get("confirm_m", defaults.confirm_m)),
        "confirm_min_conf": confirm.get(
            "min_conf", planning.get("confirm_min_conf", defaults.confirm_min_conf)
        ),
        "confirm_max_sigma_m": confirm.get(
            "max_sigma_m",
            planning.get("confirm_max_sigma_m", defaults.confirm_max_sigma_m),
        ),
        "approval_level": planning.get("approval_level", defaults.approval_level),
        "geofence_name": planning.get("geofence_name", defaults.geofence_name),
        "system_area_m": planning.get("system_area_m", defaults.system_area_m),
        "orbit_radius_fraction": planning.get(
            "orbit_radius_fraction", defaults.orbit_radius_fraction
        ),
    }
    data["approval_level"] = ApprovalLevel(str(data["approval_level"]))
    try:
        return PlanningSettings(**data)
    except (TypeError, ValueError) as exc:
        raise PlanCompilationError(f"{path}: invalid planning settings: {exc}") from exc


# ----------------------------------------------------------------------
# Geometry helpers
# ----------------------------------------------------------------------
def _clean_polygon(
    points: Sequence[Sequence[float]],
) -> list[tuple[float, float]]:
    """Convert, deduplicate and close a commander-drawn polygon."""
    cleaned: list[tuple[float, float]] = []
    for point in points:
        if len(point) != 2:
            raise PlanCompilationError("each polygon vertex must have exactly two values")
        east, north = float(point[0]), float(point[1])
        if not math.isfinite(east) or not math.isfinite(north):
            raise PlanCompilationError("polygon vertices must be finite numbers")
        candidate = (east, north)
        if not cleaned or cleaned[-1] != candidate:
            cleaned.append(candidate)
    if len(cleaned) > 1 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    if len(cleaned) < 3 or len(set(cleaned)) < 3:
        raise PlanCompilationError("a polygon needs at least three distinct vertices")
    if len(cleaned) > _MAX_POLYGON_VERTICES:
        raise PlanCompilationError(
            f"a polygon may have at most {_MAX_POLYGON_VERTICES} vertices"
        )
    polygon = ShapelyPolygon(cleaned)
    if not polygon.is_valid or polygon.area <= 0.0:
        raise PlanCompilationError("the drawn polygon is self-intersecting or empty")
    return cleaned


def _system_polygon(fleet: Fleet | None, settings: PlanningSettings) -> list[tuple[float, float]]:
    """Small square around the launch point for STATUS_QUERY/ABORT plans."""
    if fleet is not None and len(fleet) > 0:
        east = min(entry.home[0] for entry in fleet)
        north = min(entry.home[1] for entry in fleet)
    else:
        east = north = 0.0
    half = settings.system_area_m / 2.0
    return [
        (east - half, north - half),
        (east + half, north - half),
        (east + half, north + half),
        (east - half, north + half),
    ]


def _resolve_area(
    intent: MissionIntent,
    *,
    zones: ZonesConfig,
    fleet: Fleet | None,
    settings: PlanningSettings,
    drawn_polygon: Sequence[Sequence[float]] | None,
) -> PlanArea:
    if intent.area.kind is AreaKind.NAMED_ZONE:
        name = intent.area.name
        zone = zones.get(name) if name is not None else None
        if zone is None:
            raise PlanCompilationError(
                f"area {name!r} is not present in zones.yaml; refusing to guess"
            )
        return PlanArea(
            zone_id=zone.zone_id,
            polygon_enu=[(float(east), float(north)) for east, north in zone.polygon_enu],
        )
    if intent.area.kind is AreaKind.DRAWN:
        if drawn_polygon is None:
            raise PlanCompilationError(
                "the commander referred to a drawn area but no polygon was supplied"
            )
        return PlanArea(
            zone_id=_DRAWN_ZONE_ID,
            polygon_enu=_clean_polygon(drawn_polygon),
        )
    raise PlanCompilationError(
        "the intent does not name an area; ask the commander for clarification"
    )


def _mission_type(intent: MissionIntent) -> MissionType:
    if intent.intent is IntentType.STATUS_QUERY:
        return MissionType.STATUS_QUERY
    if intent.intent is IntentType.ABORT:
        return MissionType.ABORT
    rescue = intent.on_detection.value == "DISPATCH_RESCUE"
    drowning = TargetClass.DROWNING_PERSON in intent.targets
    if intent.intent is IntentType.SAR:
        return MissionType.ISR_AND_SAR if rescue else MissionType.SAR
    if intent.intent is IntentType.AREA_SEARCH:
        return MissionType.ISR_AND_SAR if rescue or drowning else MissionType.AREA_SEARCH
    if intent.intent is IntentType.PERIMETER_RECON:
        return MissionType.PERIMETER_RECON
    return MissionType.PATROL


def _orbit_params(
    area: PlanArea,
    coverage: CoverageSpec,
    settings: PlanningSettings,
) -> dict[str, Any]:
    polygon = ShapelyPolygon(area.polygon_enu)
    centroid = polygon.centroid
    radius = min(
        math.dist((centroid.x, centroid.y), vertex)
        for vertex in area.polygon_enu
    )
    return {
        "center_e": round(float(centroid.x), 3),
        "center_n": round(float(centroid.y), 3),
        "radius_m": round(max(1.0, radius * settings.orbit_radius_fraction), 3),
        "altitude_m": coverage.altitude_m,
        "turns": 1,
    }


def _template_steps(
    mission_type: MissionType,
    area: PlanArea,
    coverage: CoverageSpec,
    settings: PlanningSettings,
) -> list[PlanStep]:
    if mission_type is MissionType.STATUS_QUERY:
        return [PlanStep(id=1, action=ActionType.HOLD, params={"duration_s": 0.0})]
    if mission_type is MissionType.ABORT:
        return [PlanStep(id=1, action=ActionType.RETURN_TO_LAUNCH)]
    steps = [PlanStep(id=1, action=ActionType.TAKEOFF, params={"alt_m": coverage.altitude_m})]
    if mission_type is MissionType.PERIMETER_RECON:
        steps.append(
            PlanStep(
                id=2,
                action=ActionType.ORBIT,
                params=_orbit_params(area, coverage, settings),
            )
        )
    else:
        steps.append(
            PlanStep(id=2, action=ActionType.GRID_SCAN, params={"sector": "AUTO"})
        )
    steps.append(PlanStep(id=3, action=ActionType.RETURN_TO_LAUNCH))
    steps.append(PlanStep(id=4, action=ActionType.LAND))
    return steps


def _confirm_policy(settings: PlanningSettings) -> ConfirmPolicy:
    return ConfirmPolicy(
        min_conf=settings.confirm_min_conf,
        n_of_m=(settings.confirm_n, settings.confirm_m),
        max_sigma_m=settings.confirm_max_sigma_m,
    )


def _incident_rules(
    intent: MissionIntent,
    mission_type: MissionType,
    settings: PlanningSettings,
) -> list[IncidentRule]:
    targets = list(dict.fromkeys(intent.targets))
    if not targets and mission_type in {MissionType.SAR, MissionType.ISR_AND_SAR}:
        targets = [TargetClass.DROWNING_PERSON]
    if not targets:
        return []

    rescue_requested = intent.on_detection.value == "DISPATCH_RESCUE"
    rules: list[IncidentRule] = []
    for index, target in enumerate(targets, start=1):
        can_rescue = target in {
            TargetClass.DROWNING_PERSON,
            TargetClass.PERSON,
        }
        dispatch = None
        if rescue_requested and can_rescue:
            dispatch = DispatchSpec(
                required_role=DroneRole.ROLE_RESCUE,
                sequence=[
                    RescueStep.FLY_TO_TARGET,
                    RescueStep.DROP_FLOTATION,
                    RescueStep.TOW_TO_SHORE,
                    RescueStep.RELEASE_LINE,
                ],
                drop_alt_m=settings.drop_alt_m,
                approval=ApprovalRequirement.REQUIRED,
            )
        scout_action = (
            ScoutAction.HOVER_AND_TRACK
            if rescue_requested or intent.on_detection.value == "TRACK"
            else ScoutAction.ALERT_ONLY
        )
        rules.append(
            IncidentRule(
                id=f"R{index}",
                target_class=target,
                confirm=_confirm_policy(settings),
                scout_action=scout_action,
                dispatch=dispatch,
                notify=["DISPATCH_GROUND_TEAM"] if dispatch is not None else [],
            )
        )
    return rules


# ----------------------------------------------------------------------
# Compiler
# ----------------------------------------------------------------------
class PlanCompiler:
    """Compile intents deterministically against one gazetteer and fleet."""

    def __init__(
        self,
        *,
        zones: ZonesConfig,
        fleet: Fleet | None = None,
        settings: PlanningSettings | None = None,
    ) -> None:
        self.zones = zones
        self.fleet = fleet
        self.settings = PlanningSettings() if settings is None else settings

    def compile(
        self,
        intent: MissionIntent,
        *,
        mission_id: str,
        command_raw: str,
        drawn_polygon: Sequence[Sequence[float]] | None = None,
    ) -> MissionPlan:
        """Build one validated-shape plan from ``intent`` (no validation)."""
        if not mission_id:
            raise PlanCompilationError("mission_id must be non-empty")
        if not command_raw.strip():
            raise PlanCompilationError("command_raw must be non-empty")
        if intent.clarification is not None:
            raise PlanCompilationError(
                "the intent carries a clarification; ask the commander before planning"
            )

        mission_type = _mission_type(intent)
        settings = self.settings
        if mission_type in {MissionType.STATUS_QUERY, MissionType.ABORT}:
            area = PlanArea(
                zone_id=_SYSTEM_ZONE_ID,
                polygon_enu=_system_polygon(self.fleet, settings),
            )
        else:
            area = _resolve_area(
                intent,
                zones=self.zones,
                fleet=self.fleet,
                settings=settings,
                drawn_polygon=drawn_polygon,
            )

        coverage = CoverageSpec(
            altitude_m=settings.coverage_altitude_m,
            overlap=settings.coverage_overlap,
            speed_ms=settings.coverage_speed_ms,
            min_scouts=settings.min_scouts,
            max_scouts=settings.max_scouts,
        )
        constraints = PlanConstraints(
            min_alt_m=settings.min_alt_m,
            max_alt_m=settings.max_alt_m,
            geofence=settings.geofence_name,
            approval_level=settings.approval_level,
        )
        return MissionPlan(
            mission_id=mission_id,
            command_raw=command_raw.strip(),
            mission_type=mission_type,
            area=area,
            constraints=constraints,
            coverage=coverage,
            steps=_template_steps(mission_type, area, coverage, settings),
            incident_rules=_incident_rules(intent, mission_type, settings),
        )


def compile_plan(
    intent: MissionIntent,
    *,
    mission_id: str,
    command_raw: str,
    zones: ZonesConfig | None = None,
    fleet: Fleet | None = None,
    settings: PlanningSettings | None = None,
    drawn_polygon: Sequence[Sequence[float]] | None = None,
) -> MissionPlan:
    """Convenience wrapper that loads the default gazetteer and fleet."""
    compiler = PlanCompiler(
        zones=load_zones() if zones is None else zones,
        fleet=load_fleet_registry() if fleet is None else fleet,
        settings=load_planning_settings() if settings is None else settings,
    )
    return compiler.compile(
        intent,
        mission_id=mission_id,
        command_raw=command_raw,
        drawn_polygon=drawn_polygon,
    )
