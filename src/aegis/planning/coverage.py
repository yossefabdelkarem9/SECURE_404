"""Multi-scout coverage planning as pure functions (§6.2).

The planner is a pipeline of small, side-effect-free steps:

1. :func:`swath_width` — nadir formula or oblique image-corner projection
   through :func:`~aegis.perception.frames.pixel_to_enu`.
2. :func:`best_sweep_angle` — 0…175° in 5° steps; minimise line count, then
   turns, then prefer longer scan lines.
3. :func:`lawnmower` — Shapely intersections with parallel lines, ordered
   boustrophedon in the rotated frame.
4. :func:`scout_capacities` — ``L_i`` from :class:`~aegis.planning.EnergyModel`
   (available energy, cruise power, transit to/from home).
5. :func:`initial_scout_count` — accumulate ``0.9 · L_i`` until the total
   path (with margin) is covered.
6. :func:`split_by_capacity` — proportional contiguous chunks.
7. :func:`assign_chunks` — Hungarian assignment on
   ``dist(home, start) + dist(end, home)``.
8. :func:`verify_assignment` — exact energy check after assignment; if a
   chunk does not fit, the caller raises ``N`` and repeats.
9. :func:`vertical_layers` — transit altitudes separated by 3 m.
10. :func:`replan_after_loss` — subtract the lost drone's footprint and
    replan the uncovered polygon with the remaining scouts.

Everything is deterministic: no clock, no randomness, no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely import affinity
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
)
from shapely.ops import unary_union

from aegis.contracts import CameraSpec, EnergySpec
from aegis.perception.frames import (
    CameraCalibration,
    load_camera_calibration,
    pixel_to_enu,
    rotation_zyx,
)

from .energy import EnergyModel

__all__ = [
    "CoverageAssignment",
    "CoverageConfig",
    "CoveragePlan",
    "PathChunk",
    "ScoutCapacity",
    "ScoutState",
    "SweepChoice",
    "assign_chunks",
    "best_sweep_angle",
    "chunk_footprint",
    "coverage_ratio",
    "initial_scout_count",
    "lawnmower",
    "path_length",
    "plan_coverage",
    "replan_after_loss",
    "scout_capacities",
    "split_by_capacity",
    "split_path",
    "swath_width",
    "verify_assignment",
    "vertical_layers",
]

Geometry = Any
Point2 = tuple[float, float]


# ----------------------------------------------------------------------
# Inputs
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ScoutState:
    """A scout that may join a coverage mission."""

    drone_id: str
    home_enu: Point2
    battery_pct: float
    energy: EnergySpec
    max_speed_ms: float = 8.0

    def __post_init__(self) -> None:
        if not self.drone_id:
            raise ValueError("drone_id must be non-empty")
        if not 0.0 <= self.battery_pct <= 100.0:
            raise ValueError("battery_pct must be in [0, 100]")
        if self.max_speed_ms <= 0.0:
            raise ValueError("max_speed_ms must be positive")


@dataclass(frozen=True, slots=True)
class CoverageConfig:
    """Scan parameters shared by every scout."""

    camera: CameraSpec
    altitude_m: float = 30.0
    overlap: float = 0.2
    speed_ms: float = 8.0
    margin: float = 0.10
    reserve_pct: float = 20.0
    hold_s: float = 30.0
    energy_safety_factor: float = 1.2
    min_scouts: int = 1
    max_scouts: int | None = None
    sweep_step_deg: float = 5.0
    transit_s: float | None = None
    transit_offset_m: float = 5.0
    layer_separation_m: float = 3.0

    def __post_init__(self) -> None:
        if self.altitude_m <= 0.0:
            raise ValueError("altitude_m must be positive")
        if not 0.0 <= self.overlap < 1.0:
            raise ValueError("overlap must be in [0, 1)")
        if self.speed_ms <= 0.0:
            raise ValueError("speed_ms must be positive")
        if self.margin < 0.0:
            raise ValueError("margin cannot be negative")
        if not 0.0 <= self.reserve_pct <= 100.0:
            raise ValueError("reserve_pct must be in [0, 100]")
        if self.hold_s < 0.0:
            raise ValueError("hold_s cannot be negative")
        if self.energy_safety_factor <= 0.0:
            raise ValueError("energy_safety_factor must be positive")
        if self.min_scouts < 1:
            raise ValueError("min_scouts must be at least 1")
        if self.max_scouts is not None and self.max_scouts < self.min_scouts:
            raise ValueError("max_scouts must be >= min_scouts")
        if self.sweep_step_deg <= 0.0 or self.sweep_step_deg > 180.0:
            raise ValueError("sweep_step_deg must be in (0, 180]")
        if self.transit_s is not None and self.transit_s < 0.0:
            raise ValueError("transit_s cannot be negative")
        if self.transit_offset_m < 0.0:
            raise ValueError("transit_offset_m cannot be negative")
        if self.layer_separation_m <= 0.0:
            raise ValueError("layer_separation_m must be positive")


@dataclass(frozen=True, slots=True)
class ScoutCapacity:
    """Executable scan length for one scout (§6.2 step 5)."""

    scout: ScoutState
    available_wh: float
    transit_s: float
    scan_s: float
    capacity_m: float
    usable_m: float
    speed_ms: float


@dataclass(frozen=True, slots=True)
class SweepChoice:
    """Result of the 0…175° sweep search."""

    angle_rad: float
    line_count: int
    turns: int
    total_length_m: float


@dataclass(frozen=True, slots=True)
class PathChunk:
    """A contiguous slice of the global lawnmower path."""

    index: int
    points: tuple[Point2, ...]
    length_m: float

    @property
    def start(self) -> Point2:
        return self.points[0]

    @property
    def end(self) -> Point2:
        return self.points[-1]


@dataclass(frozen=True, slots=True)
class CoverageAssignment:
    """One scout and the chunk it will fly."""

    chunk_index: int
    drone_id: str
    chunk: PathChunk
    scan_altitude_m: float
    transit_altitude_m: float
    speed_ms: float
    energy_need_wh: float
    energy_available_wh: float
    margin: float
    feasible: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class CoveragePlan:
    """Feasible plan or an explicit, explained refusal."""

    feasible: bool
    n: int
    sweep_angle_rad: float
    swath_m: float
    path: tuple[Point2, ...]
    path_length_m: float
    total_length_m: float
    assignments: tuple[CoverageAssignment, ...]
    transit_altitudes_m: tuple[float, ...]
    reason: str | None = None
    suggestions: tuple[str, ...] = ()


# ----------------------------------------------------------------------
# Geometry helpers
# ----------------------------------------------------------------------
def _as_geometry(polygon: Geometry) -> Geometry:
    geometry = (
        polygon if isinstance(polygon, (Polygon, MultiPolygon)) else Polygon(polygon)
    )
    if geometry.is_empty or geometry.area <= 0.0:
        raise ValueError("polygon must have a positive area")
    if not geometry.is_valid:
        raise ValueError("polygon must be valid (no self-intersections)")
    return geometry


def _default_calibration(camera: CameraSpec) -> CameraCalibration:
    if camera.intrinsics_file and Path(camera.intrinsics_file).exists():
        return load_camera_calibration(camera.intrinsics_file)
    focal = (camera.width / 2.0) / math.tan(math.radians(camera.hfov_deg) / 2.0)
    matrix = np.array(
        [
            [focal, 0.0, camera.width / 2.0],
            [0.0, focal, camera.height / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    return CameraCalibration(
        width=camera.width,
        height=camera.height,
        K=matrix,
        dist=np.zeros(5, dtype=np.float64),
    )


def _line_segments(geometry: Geometry) -> list[Any]:
    if geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [geometry]
    if isinstance(geometry, MultiLineString):
        return list(geometry.geoms)
    if isinstance(geometry, GeometryCollection):
        segments: list[Any] = []
        for part in geometry.geoms:
            segments.extend(_line_segments(part))
        return segments
    return []


def _scan_rows(geometry: Geometry, swath_m: float) -> list[list[Any]]:
    """Parallel scan rows spread evenly across the rotated bounding box.

    ``n = ceil(height / swath)`` rows are centred at ``min_y + (i + 0.5) *
    height / n``.  Even spacing matters: stepping by exactly ``swath`` from
    the bottom leaves an uncovered sliver at the top whenever the height is
    not a multiple of the swath.
    """
    min_x, min_y, max_x, max_y = geometry.bounds
    height = max_y - min_y
    if height <= 0.0:
        return []
    count = max(1, math.ceil(height / swath_m - 1e-9))
    spacing = height / count
    rows: list[list[Any]] = []
    for index in range(count):
        offset = min_y + (index + 0.5) * spacing
        line = LineString([(min_x - 1.0, offset), (max_x + 1.0, offset)])
        segments = _line_segments(geometry.intersection(line))
        segments.sort(key=lambda segment: segment.bounds[0])
        rows.append(segments)
    return rows


def _rotate_points(points: Sequence[Point2], angle_rad: float) -> list[Point2]:
    cosine, sine = math.cos(angle_rad), math.sin(angle_rad)
    return [
        (x * cosine - y * sine, x * sine + y * cosine)
        for x, y in points
    ]


# ----------------------------------------------------------------------
# 1. Swath width
# ----------------------------------------------------------------------
def swath_width(
    altitude_m: float,
    camera: CameraSpec,
    *,
    overlap: float = 0.0,
    tilt_down_rad: float | None = None,
    heading_rad: float = 0.0,
    calibration: CameraCalibration | None = None,
    ground_z: float = 0.0,
) -> float:
    """Effective across-track swath at ``altitude_m`` (§6.2 step 1).

    Nadir cameras use ``2·h·tan(HFOV/2)``.  Oblique cameras project the four
    image corners with :func:`pixel_to_enu` and take the extent perpendicular
    to ``heading_rad``.
    """
    if altitude_m <= 0.0:
        raise ValueError("altitude_m must be positive")
    if not 0.0 <= overlap < 1.0:
        raise ValueError("overlap must be in [0, 1)")

    tilt = (
        math.radians(camera.tilt_down_deg)
        if tilt_down_rad is None
        else tilt_down_rad
    )
    if tilt >= math.radians(89.0):
        raw = 2.0 * altitude_m * math.tan(math.radians(camera.hfov_deg) / 2.0)
    else:
        calibration = calibration or _default_calibration(camera)
        rotation = rotation_zyx(heading_rad, 0.0, 0.0)
        drone = (0.0, 0.0, altitude_m + ground_z)
        corners = (
            (0.0, 0.0),
            (camera.width - 1.0, 0.0),
            (camera.width - 1.0, camera.height - 1.0),
            (0.0, camera.height - 1.0),
        )
        across: list[float] = []
        for u, v in corners:
            hit = pixel_to_enu(
                u,
                v,
                calibration.K,
                calibration.dist,
                rotation,
                tilt,
                drone,
                ground_z=ground_z,
            )
            if hit is None:
                continue
            east, north = hit.pos_enu[0], hit.pos_enu[1]
            across.append(-east * math.sin(heading_rad) + north * math.cos(heading_rad))
        if len(across) < 2:
            raise ValueError("camera footprint does not intersect the ground")
        raw = max(across) - min(across)
    return raw * (1.0 - overlap)


# ----------------------------------------------------------------------
# 2. Sweep angle and 3. lawnmower path
# ----------------------------------------------------------------------
def best_sweep_angle(
    polygon: Geometry,
    swath_m: float,
    *,
    step_deg: float = 5.0,
) -> SweepChoice:
    """Try 0…175° and minimise lines, then turns, then prefer longer lines."""
    if swath_m <= 0.0:
        raise ValueError("swath_m must be positive")
    if step_deg <= 0.0 or step_deg > 180.0:
        raise ValueError("step_deg must be in (0, 180]")
    geometry = _as_geometry(polygon)
    best: SweepChoice | None = None
    steps = round(180.0 / step_deg)
    for index in range(steps):
        angle_deg = index * step_deg
        rotated = affinity.rotate(geometry, -angle_deg, origin=(0.0, 0.0))
        _, min_y, _, max_y = rotated.bounds
        line_count = max(1, math.ceil((max_y - min_y) / swath_m - 1e-9))
        rows = _scan_rows(rotated, swath_m)
        segments = [segment for row in rows for segment in row]
        turns = max(0, len(segments) - 1)
        total_length = sum(float(segment.length) for segment in segments)
        candidate = SweepChoice(
            angle_rad=math.radians(angle_deg),
            line_count=line_count,
            turns=turns,
            total_length_m=total_length,
        )
        key = (line_count, turns, -total_length)
        if best is None or key < (
            best.line_count,
            best.turns,
            -best.total_length_m,
        ):
            best = candidate
    assert best is not None
    return best


def lawnmower(
    polygon: Geometry,
    swath_m: float,
    angle_rad: float,
) -> list[Point2]:
    """Generate a boustrophedon path in world ENU at ``angle_rad``."""
    if swath_m <= 0.0:
        raise ValueError("swath_m must be positive")
    geometry = _as_geometry(polygon)
    angle_deg = math.degrees(angle_rad)
    rotated = affinity.rotate(geometry, -angle_deg, origin=(0.0, 0.0))
    rows = _scan_rows(rotated, swath_m)

    rotated_points: list[Point2] = []
    for row_index, row in enumerate(rows):
        # A true boustrophedon reverses the direction of every other row,
        # including the coordinate order inside each segment.
        if row_index % 2 == 0:
            ordered = [
                [(float(x), float(y)) for x, y in segment.coords]
                for segment in row
            ]
        else:
            ordered = [
                [(float(x), float(y)) for x, y in segment.coords][::-1]
                for segment in reversed(row)
            ]
        for coordinates in ordered:
            if not rotated_points:
                rotated_points.extend(coordinates)
            else:
                if rotated_points[-1] != coordinates[0]:
                    rotated_points.append(coordinates[0])
                rotated_points.extend(coordinates[1:])

    if not rotated_points:
        return []
    return _rotate_points(rotated_points, angle_rad)


def path_length(path: Sequence[Point2]) -> float:
    """Polyline length in metres."""
    return sum(math.dist(first, second) for first, second in pairwise(path))


# ----------------------------------------------------------------------
# 4-5. Scout capacities and initial N
# ----------------------------------------------------------------------
def scout_capacities(
    scouts: Sequence[ScoutState],
    polygon: Geometry,
    config: CoverageConfig,
) -> list[ScoutCapacity]:
    """Compute ``L_i`` for every scout (§6.2 step 5)."""
    geometry = _as_geometry(polygon)
    capacities: list[ScoutCapacity] = []
    for scout in scouts:
        model = EnergyModel(scout.energy)
        available = model.available_wh(scout.battery_pct, reserve_pct=config.reserve_pct)
        speed = min(config.speed_ms, scout.max_speed_ms)
        transit_distance = float(geometry.distance(Point(scout.home_enu)))
        transit_s = (
            config.transit_s
            if config.transit_s is not None
            else 2.0 * transit_distance / speed
        )
        scan_s = (
            available
            / (config.energy_safety_factor * scout.energy.p_cruise_w)
            * 3600.0
            - transit_s
        )
        capacity = speed * max(0.0, scan_s)
        capacities.append(
            ScoutCapacity(
                scout=scout,
                available_wh=available,
                transit_s=transit_s,
                scan_s=scan_s,
                capacity_m=capacity,
                usable_m=0.9 * capacity,
                speed_ms=speed,
            )
        )
    return capacities


def initial_scout_count(
    capacities: Sequence[ScoutCapacity],
    total_length_m: float,
    config: CoverageConfig,
) -> int:
    """Accumulate ``0.9·L_i`` until ``total_length_m`` is covered (§6.2 step 6)."""
    if total_length_m <= 0.0:
        return 0
    ordered = sorted(capacities, key=lambda capacity: (-capacity.usable_m, capacity.scout.drone_id))
    covered = 0.0
    count = 0
    for capacity in ordered:
        if covered >= total_length_m:
            break
        covered += capacity.usable_m
        count += 1
    count = max(config.min_scouts, count)
    if config.max_scouts is not None:
        count = min(count, config.max_scouts)
    return min(count, len(capacities))


# ----------------------------------------------------------------------
# 6-7. Proportional chunks and Hungarian assignment
# ----------------------------------------------------------------------
def _point_at(path: Sequence[Point2], distance_m: float) -> Point2:
    if distance_m <= 0.0:
        return path[0]
    travelled = 0.0
    for first, second in pairwise(path):
        segment = math.dist(first, second)
        if travelled + segment >= distance_m:
            if segment <= 1e-12:
                return second
            ratio = (distance_m - travelled) / segment
            return (
                first[0] + ratio * (second[0] - first[0]),
                first[1] + ratio * (second[1] - first[1]),
            )
        travelled += segment
    return path[-1]


def _slice_path(path: Sequence[Point2], start_m: float, end_m: float) -> list[Point2]:
    if end_m <= start_m:
        point = _point_at(path, start_m)
        return [point, point]
    sliced: list[Point2] = [_point_at(path, start_m)]
    travelled = 0.0
    for first, second in pairwise(path):
        segment = math.dist(first, second)
        next_travelled = travelled + segment
        if travelled > start_m and next_travelled < end_m:
            sliced.append(second)
        travelled = next_travelled
    sliced.append(_point_at(path, end_m))
    cleaned: list[Point2] = [sliced[0]]
    for point in sliced[1:]:
        if point != cleaned[-1]:
            cleaned.append(point)
    return cleaned


def split_path(path: Sequence[Point2], shares: Sequence[float]) -> list[PathChunk]:
    """Cut a polyline into contiguous chunks with the given length shares."""
    if len(path) < 2:
        raise ValueError("path needs at least two points")
    if not shares or any(share <= 0.0 for share in shares):
        raise ValueError("shares must be positive")
    total = path_length(path)
    if total <= 0.0:
        raise ValueError("path must have a positive length")
    normalised = [share / sum(shares) for share in shares]
    chunks: list[PathChunk] = []
    start = 0.0
    for index, share in enumerate(normalised):
        end = total if index == len(normalised) - 1 else start + total * share
        points = tuple(_slice_path(path, start, end))
        chunks.append(PathChunk(index=index, points=points, length_m=end - start))
        start = end
    return chunks


def split_by_capacity(
    path: Sequence[Point2],
    capacities_m: Sequence[float],
) -> list[PathChunk]:
    """Split proportionally to usable capacities (``0.9·L_i``)."""
    if not capacities_m or any(capacity <= 0.0 for capacity in capacities_m):
        raise ValueError("capacities must be positive")
    return split_path(path, capacities_m)


def assign_chunks(
    chunks: Sequence[PathChunk],
    capacities: Sequence[ScoutCapacity],
    config: CoverageConfig,
    polygon: Geometry,
    *,
    swath_m: float,
) -> list[CoverageAssignment]:
    """Hungarian assignment on ``dist(home,start) + dist(end,home)``."""
    if len(chunks) > len(capacities):
        raise ValueError("more chunks than scouts")
    if not chunks:
        return []
    geometry = _as_geometry(polygon)
    del geometry  # polygon is kept in the signature for callers/tests
    cost = np.zeros((len(chunks), len(capacities)), dtype=np.float64)
    for row, chunk in enumerate(chunks):
        for column, capacity in enumerate(capacities):
            home = capacity.scout.home_enu
            cost[row, column] = math.dist(home, chunk.start) + math.dist(chunk.end, home)
    rows, columns = linear_sum_assignment(cost)
    assigned: dict[int, ScoutCapacity] = {}
    for row, column in zip(rows, columns, strict=True):
        assigned[int(row)] = capacities[int(column)]

    assignments: list[CoverageAssignment] = []
    for index, chunk in enumerate(chunks):
        capacity = assigned[index]
        energy_need = (
            config.energy_safety_factor
            * capacity.scout.energy.p_cruise_w
            * (chunk.length_m / capacity.speed_ms + capacity.transit_s)
            / 3600.0
        )
        margin = (
            (capacity.available_wh - energy_need) / capacity.available_wh
            if capacity.available_wh > 0.0
            else -1.0
        )
        feasible = energy_need <= capacity.available_wh and chunk.length_m <= capacity.usable_m
        reason = None
        if not feasible:
            reason = "battery" if energy_need > capacity.available_wh else "capacity"
        assignments.append(
            CoverageAssignment(
                chunk_index=chunk.index,
                drone_id=capacity.scout.drone_id,
                chunk=chunk,
                scan_altitude_m=config.altitude_m,
                transit_altitude_m=0.0,
                speed_ms=capacity.speed_ms,
                energy_need_wh=energy_need,
                energy_available_wh=capacity.available_wh,
                margin=margin,
                feasible=feasible,
                reason=reason,
            )
        )
    del swath_m
    return assignments


def verify_assignment(
    assignment: CoverageAssignment,
    capacity: ScoutCapacity,
    config: CoverageConfig,
) -> CoverageAssignment:
    """Recompute the exact post-assignment energy check (§6.2 step 8)."""
    energy_need = (
        config.energy_safety_factor
        * capacity.scout.energy.p_cruise_w
        * (assignment.chunk.length_m / capacity.speed_ms + capacity.transit_s)
        / 3600.0
    )
    margin = (
        (capacity.available_wh - energy_need) / capacity.available_wh
        if capacity.available_wh > 0.0
        else -1.0
    )
    feasible = (
        energy_need <= capacity.available_wh
        and assignment.chunk.length_m <= capacity.usable_m
    )
    reason = None
    if not feasible:
        reason = "battery" if energy_need > capacity.available_wh else "capacity"
    return replace(
        assignment,
        energy_need_wh=energy_need,
        energy_available_wh=capacity.available_wh,
        margin=margin,
        feasible=feasible,
        reason=reason,
    )


# ----------------------------------------------------------------------
# 9. Altitude layers
# ----------------------------------------------------------------------
def vertical_layers(
    count: int,
    scan_altitude_m: float,
    *,
    transit_offset_m: float = 5.0,
    separation_m: float = 3.0,
) -> tuple[float, ...]:
    """Transit altitudes ``z_scan + 5 + 3·idx`` (§6.2 step 9)."""
    if count < 0:
        raise ValueError("count cannot be negative")
    if scan_altitude_m <= 0.0:
        raise ValueError("scan_altitude_m must be positive")
    if transit_offset_m < 0.0:
        raise ValueError("transit_offset_m cannot be negative")
    if separation_m <= 0.0:
        raise ValueError("separation_m must be positive")
    return tuple(
        scan_altitude_m + transit_offset_m + separation_m * index
        for index in range(count)
    )


# ----------------------------------------------------------------------
# Footprints and coverage ratio
# ----------------------------------------------------------------------
def _footprints(path: Sequence[Point2], swath_m: float) -> list[Any]:
    if swath_m <= 0.0:
        raise ValueError("swath_m must be positive")
    return [
        LineString([first, second]).buffer(
            swath_m / 2.0, cap_style=2, join_style=2
        )
        for first, second in pairwise(path)
        if first != second
    ]


def chunk_footprint(path: Sequence[Point2], swath_m: float) -> Geometry:
    """Union of the flat-capped swaths swept by a polyline."""
    footprints = _footprints(path, swath_m)
    if not footprints:
        return Polygon()
    return unary_union(footprints)


def coverage_ratio(
    polygon: Geometry,
    path: Sequence[Point2],
    swath_m: float,
) -> float:
    """Fraction of ``polygon`` covered by the swath around ``path``."""
    geometry = _as_geometry(polygon)
    footprints = _footprints(path, swath_m)
    if not footprints:
        return 0.0
    covered = unary_union(footprints).intersection(geometry)
    return float(covered.area / geometry.area)


# ----------------------------------------------------------------------
# Orchestration
# ----------------------------------------------------------------------
def _infeasible(
    reason: str,
    suggestions: Sequence[str],
    *,
    n: int,
    swath_m: float,
    angle_rad: float,
    path: Sequence[Point2],
    path_len: float,
    total_len: float,
) -> CoveragePlan:
    return CoveragePlan(
        feasible=False,
        n=n,
        sweep_angle_rad=angle_rad,
        swath_m=swath_m,
        path=tuple(path),
        path_length_m=path_len,
        total_length_m=total_len,
        assignments=(),
        transit_altitudes_m=(),
        reason=reason,
        suggestions=tuple(suggestions),
    )


def plan_coverage(
    polygon: Geometry,
    scouts: Sequence[ScoutState],
    config: CoverageConfig,
) -> CoveragePlan:
    """Full §6.2 pipeline; returns a feasible plan or an explained refusal."""
    geometry = _as_geometry(polygon)
    if not scouts:
        return _infeasible(
            "no scouts available",
            ("add a scout", "reduce the search area"),
            n=0,
            swath_m=0.0,
            angle_rad=0.0,
            path=(),
            path_len=0.0,
            total_len=0.0,
        )

    swath = swath_width(
        config.altitude_m,
        config.camera,
        overlap=config.overlap,
    )
    choice = best_sweep_angle(geometry, swath, step_deg=config.sweep_step_deg)
    path = lawnmower(geometry, swath, choice.angle_rad)
    path_len = path_length(path)
    total_len = path_len * (1.0 + config.margin)
    capacities = scout_capacities(scouts, geometry, config)

    n_start = max(
        config.min_scouts,
        initial_scout_count(capacities, total_len, config),
    )
    max_n = len(scouts) if config.max_scouts is None else min(len(scouts), config.max_scouts)
    if n_start > max_n or sum(capacity.usable_m for capacity in capacities) < total_len:
        return _infeasible(
            "the area exceeds the current fleet capacity",
            (
                "add scouts",
                "reduce the search area",
                "plan multiple sorties with battery swaps",
            ),
            n=min(n_start, max_n),
            swath_m=swath,
            angle_rad=choice.angle_rad,
            path=path,
            path_len=path_len,
            total_len=total_len,
        )

    last_reason = "no feasible assignment"
    for n in range(n_start, max_n + 1):
        selected = sorted(
            capacities,
            key=lambda capacity: (-capacity.usable_m, capacity.scout.drone_id),
        )[:n]
        chunks = split_by_capacity(path, [capacity.usable_m for capacity in selected])
        assignments = assign_chunks(
            chunks,
            selected,
            config,
            geometry,
            swath_m=swath,
        )
        by_id = {capacity.scout.drone_id: capacity for capacity in selected}
        verified = [
            verify_assignment(assignment, by_id[assignment.drone_id], config)
            for assignment in assignments
        ]
        if all(assignment.feasible for assignment in verified):
            layers = vertical_layers(
                n,
                config.altitude_m,
                transit_offset_m=config.transit_offset_m,
                separation_m=config.layer_separation_m,
            )
            layer_by_id = {
                capacity.scout.drone_id: layers[index]
                for index, capacity in enumerate(selected)
            }
            final = tuple(
                replace(
                    assignment,
                    transit_altitude_m=layer_by_id[assignment.drone_id],
                )
                for assignment in verified
            )
            return CoveragePlan(
                feasible=True,
                n=n,
                sweep_angle_rad=choice.angle_rad,
                swath_m=swath,
                path=tuple(path),
                path_length_m=path_len,
                total_length_m=total_len,
                assignments=final,
                transit_altitudes_m=layers,
            )
        last_reason = next(
            (
                assignment.reason or "infeasible"
                for assignment in verified
                if not assignment.feasible
            ),
            "infeasible",
        )

    return _infeasible(
        last_reason,
        ("add scouts", "reduce the search area", "plan multiple sorties"),
        n=max_n,
        swath_m=swath,
        angle_rad=choice.angle_rad,
        path=path,
        path_len=path_len,
        total_len=total_len,
    )


def replan_after_loss(
    polygon: Geometry,
    plan: CoveragePlan,
    remaining_scouts: Sequence[ScoutState],
    lost_drone_id: str,
    config: CoverageConfig,
) -> CoveragePlan:
    """Replan the uncovered area after a scout is lost (§6.2 step 10)."""
    geometry = _as_geometry(polygon)
    lost = next(
        (
            assignment
            for assignment in plan.assignments
            if assignment.drone_id == lost_drone_id
        ),
        None,
    )
    if lost is None:
        return plan_coverage(geometry, remaining_scouts, config)

    footprint = chunk_footprint(lost.chunk.points, plan.swath_m)
    remaining = geometry.difference(footprint)
    if remaining.is_empty or remaining.area <= 1e-9:
        return CoveragePlan(
            feasible=True,
            n=0,
            sweep_angle_rad=plan.sweep_angle_rad,
            swath_m=plan.swath_m,
            path=(),
            path_length_m=0.0,
            total_length_m=0.0,
            assignments=(),
            transit_altitudes_m=(),
        )
    return plan_coverage(remaining, remaining_scouts, config)
