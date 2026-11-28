"""Shore-point selection and victim drift tracking (spec §6.4).

Two independent pieces live here:

- **Shore selection.**  ``shoreline.yaml`` describes the coast as an ENU
  polyline plus a small set of hand-over points.  A rescue may only end on a
  point marked ``access: true``: a cliff is a perfectly valid piece of coast
  and a completely invalid place to hand a survivor to a ground team.  The
  cost of a candidate ``S`` is the one from §6.4::

      J(S) = d(T, S) / v_tow + beta · d(S, base_ground_team) / v_team

  Candidates whose straight path crosses an obstacle, or that lie outside
  the geofence, are rejected with an explicit reason.  Ties are broken by
  access-point id and coordinates so two runs always agree.

- **Drift tracking.**  The victim is not stationary.  ``DriftTracker`` is a
  constant-velocity Kalman filter over ``[x, y, vx, vy]`` fed by the
  geolocated pixel measurements of §3.5 (measurement variance comes from
  ``sigma_m``).  The incident manager re-runs the filter and the shore
  selection every two seconds while the rescue is active (§6.4).

Everything is deterministic and pure apart from the filter's own state.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np
import numpy.typing as npt
from shapely.geometry import LineString, Polygon

from aegis.core.world_config import GeofenceConfig, ShorelineConfig

__all__ = [
    "DriftTracker",
    "ShoreCandidate",
    "ShoreChoice",
    "ShoreRejection",
    "choose_shore_point",
    "sample_shoreline",
    "shore_candidates",
]

Point2 = tuple[float, float]

_DEFAULT_SPACING_M = 10.0
"""Candidate spacing along the coastline (§6.4: one point every 10 m)."""


@dataclass(frozen=True, slots=True)
class ShoreCandidate:
    """One possible hand-over point on the coast."""

    enu: Point2
    access_id: str | None = None
    along_m: float = 0.0


@dataclass(frozen=True, slots=True)
class ShoreRejection:
    """A candidate that was considered and refused, with the reason."""

    enu: Point2
    access_id: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class ShoreChoice:
    """Best hand-over point, or an explained refusal."""

    feasible: bool
    point: Point2 | None
    access_id: str | None
    cost_s: float | None
    tow_time_s: float | None
    team_time_s: float | None
    tow_distance_m: float | None
    team_distance_m: float | None
    rejected: tuple[ShoreRejection, ...] = ()
    reason: str | None = None


# ----------------------------------------------------------------------
# Candidate generation
# ----------------------------------------------------------------------
def sample_shoreline(
    points_enu: Sequence[Point2],
    spacing_m: float = _DEFAULT_SPACING_M,
) -> list[ShoreCandidate]:
    """Sample a coastline polyline every ``spacing_m`` metres.

    The first and last vertices are always included, and duplicate points
    (zero-length segments) are skipped.  ``along_m`` is the cumulative
    distance from the start of the polyline.
    """
    if spacing_m <= 0.0:
        raise ValueError("spacing_m must be positive")
    if len(points_enu) < 2:
        raise ValueError("points_enu needs at least two vertices")

    samples: list[ShoreCandidate] = []
    travelled = 0.0
    next_at = 0.0
    for first, second in pairwise(points_enu):
        segment = math.dist(first, second)
        if segment <= 1e-9:
            continue
        while next_at <= travelled + segment + 1e-9:
            ratio = (next_at - travelled) / segment
            point = (
                first[0] + (second[0] - first[0]) * ratio,
                first[1] + (second[1] - first[1]) * ratio,
            )
            samples.append(ShoreCandidate(enu=point, along_m=next_at))
            next_at += spacing_m
        travelled += segment

    end = points_enu[-1]
    if not samples or math.dist(samples[-1].enu, end) > 1e-9:
        samples.append(ShoreCandidate(enu=end, along_m=travelled))
    return samples


def shore_candidates(
    shoreline: ShorelineConfig,
    *,
    spacing_m: float = _DEFAULT_SPACING_M,
) -> list[ShoreCandidate]:
    """Return the points a rescue is allowed to end on.

    When the file declares accessible hand-over points those are the
    candidates (the ``access: true`` filter of §6.4).  If it declares none,
    the coastline itself is sampled every ``spacing_m`` so the planner still
    has somewhere to go; the caller can then decide whether an unmarked
    beach is usable.
    """
    accessible = shoreline.accessible_points()
    if shoreline.access_points:
        return [
            ShoreCandidate(enu=point.enu, access_id=point.id)
            for point in accessible
        ]
    return sample_shoreline(shoreline.points_enu, spacing_m)


# ----------------------------------------------------------------------
# Geometry checks
# ----------------------------------------------------------------------
def _crosses_obstacle(
    start: Point2,
    end: Point2,
    obstacles: Sequence[Polygon],
) -> bool:
    if not obstacles:
        return False
    segment = LineString([start, end])
    return any(segment.crosses(obstacle) for obstacle in obstacles)


def _inside_geofence(point: Point2, geofence: GeofenceConfig | None) -> bool:
    if geofence is None:
        return True
    return geofence.contains_horizontal(point[0], point[1])


# ----------------------------------------------------------------------
# J(S) selection
# ----------------------------------------------------------------------
def choose_shore_point(
    target_enu: Point2,
    shoreline: ShorelineConfig,
    ground_team_base_enu: Point2,
    *,
    v_tow_ms: float = 2.0,
    v_team_ms: float = 8.0,
    beta: float = 0.5,
    obstacles: Sequence[Polygon] = (),
    geofence: GeofenceConfig | None = None,
    spacing_m: float = _DEFAULT_SPACING_M,
) -> ShoreChoice:
    """Pick the hand-over point minimising ``J(S)`` (§6.4).

    ``beta`` trades towing time against the ground team's driving time;
    the default 0.5 is the value from the specification.  Every rejected
    candidate is reported so the commander can see *why* a nearby beach was
    not used.
    """
    if v_tow_ms <= 0.0:
        raise ValueError("v_tow_ms must be positive")
    if v_team_ms <= 0.0:
        raise ValueError("v_team_ms must be positive")
    if beta < 0.0:
        raise ValueError("beta cannot be negative")

    candidates = shore_candidates(shoreline, spacing_m=spacing_m)
    if not candidates:
        return ShoreChoice(
            feasible=False,
            point=None,
            access_id=None,
            cost_s=None,
            tow_time_s=None,
            team_time_s=None,
            tow_distance_m=None,
            team_distance_m=None,
            reason="no accessible shore point",
        )

    rejected: list[ShoreRejection] = []
    best: tuple[float, ShoreCandidate, float, float] | None = None
    best_key: tuple[float, str, Point2] = (math.inf, "", (math.inf, math.inf))
    target_ok = _inside_geofence(target_enu, geofence)

    for candidate in candidates:
        point = candidate.enu
        if not target_ok:
            rejected.append(
                ShoreRejection(point, candidate.access_id, "target outside geofence")
            )
            continue
        if not _inside_geofence(point, geofence):
            rejected.append(
                ShoreRejection(point, candidate.access_id, "shore outside geofence")
            )
            continue
        if _crosses_obstacle(target_enu, point, obstacles):
            rejected.append(
                ShoreRejection(point, candidate.access_id, "path crosses obstacle")
            )
            continue

        tow_distance = math.dist(target_enu, point)
        team_distance = math.dist(point, ground_team_base_enu)
        tow_time = tow_distance / v_tow_ms
        team_time = team_distance / v_team_ms
        cost = tow_time + beta * team_time
        key = (cost, candidate.access_id or "", point)
        if best is None or key < best_key:
            best = (cost, candidate, tow_distance, team_distance)
            best_key = key

    if best is None:
        return ShoreChoice(
            feasible=False,
            point=None,
            access_id=None,
            cost_s=None,
            tow_time_s=None,
            team_time_s=None,
            tow_distance_m=None,
            team_distance_m=None,
            rejected=tuple(rejected),
            reason="no accessible shore point",
        )

    cost, candidate, tow_distance, team_distance = best
    return ShoreChoice(
        feasible=True,
        point=candidate.enu,
        access_id=candidate.access_id,
        cost_s=cost,
        tow_time_s=tow_distance / v_tow_ms,
        team_time_s=team_distance / v_team_ms,
        tow_distance_m=tow_distance,
        team_distance_m=team_distance,
        rejected=tuple(rejected),
    )


# ----------------------------------------------------------------------
# Drift tracking
# ----------------------------------------------------------------------
def _identity4() -> npt.NDArray[np.float64]:
    return np.eye(4, dtype=np.float64)


@dataclass(slots=True)
class DriftTracker:
    """Constant-velocity Kalman filter for a drifting victim (§6.4).

    State is ``[east, north, v_east, v_north]``.  ``predict`` advances the
    estimate and grows the covariance; ``update`` fuses one geolocated
    measurement whose variance is ``sigma_m²``.  Both are O(1) and use no
    randomness, so a replayed mission produces the same track.
    """

    initial_enu: Point2
    initial_velocity_ms: Point2 = (0.0, 0.0)
    position_var_m2: float = 9.0
    velocity_var_m2s2: float = 1.0
    accel_var_m2s4: float = 0.25
    measurement_var_m2: float = 9.0
    _state: npt.NDArray[np.float64] = field(init=False, repr=False)
    _cov: npt.NDArray[np.float64] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.position_var_m2 <= 0.0:
            raise ValueError("position_var_m2 must be positive")
        if self.velocity_var_m2s2 <= 0.0:
            raise ValueError("velocity_var_m2s2 must be positive")
        if self.accel_var_m2s4 < 0.0:
            raise ValueError("accel_var_m2s4 cannot be negative")
        if self.measurement_var_m2 <= 0.0:
            raise ValueError("measurement_var_m2 must be positive")
        self._state = np.array(
            [
                self.initial_enu[0],
                self.initial_enu[1],
                self.initial_velocity_ms[0],
                self.initial_velocity_ms[1],
            ],
            dtype=np.float64,
        )
        self._cov = np.diag(
            [
                self.position_var_m2,
                self.position_var_m2,
                self.velocity_var_m2s2,
                self.velocity_var_m2s2,
            ]
        ).astype(np.float64)

    @property
    def position_enu(self) -> Point2:
        """Current best estimate of the victim position."""
        return (float(self._state[0]), float(self._state[1]))

    @property
    def velocity_ms(self) -> Point2:
        """Current best estimate of the drift velocity."""
        return (float(self._state[2]), float(self._state[3]))

    @property
    def position_sigma_m(self) -> float:
        """One-sigma horizontal position uncertainty."""
        return float(math.sqrt(max(0.0, self._cov[0, 0] + self._cov[1, 1]) / 2.0))

    def predict(self, dt_s: float) -> Point2:
        """Advance the estimate by ``dt_s`` seconds without a measurement."""
        if dt_s < 0.0:
            raise ValueError("dt_s cannot be negative")
        if dt_s == 0.0:
            return self.position_enu

        transition = _identity4()
        transition[0, 2] = dt_s
        transition[1, 3] = dt_s

        q = self.accel_var_m2s4
        dt2 = dt_s * dt_s
        dt3 = dt2 * dt_s
        dt4 = dt2 * dt2
        process = q * np.array(
            [
                [dt4 / 4.0, 0.0, dt3 / 2.0, 0.0],
                [0.0, dt4 / 4.0, 0.0, dt3 / 2.0],
                [dt3 / 2.0, 0.0, dt2, 0.0],
                [0.0, dt3 / 2.0, 0.0, dt2],
            ],
            dtype=np.float64,
        )
        self._state = transition @ self._state
        self._cov = transition @ self._cov @ transition.T + process
        return self.position_enu

    def update(
        self,
        measurement_enu: Point2,
        *,
        sigma_m: float | None = None,
    ) -> Point2:
        """Fuse one measurement and return the corrected position."""
        variance = (
            self.measurement_var_m2 if sigma_m is None else float(sigma_m) ** 2
        )
        if variance <= 0.0:
            raise ValueError("sigma_m must be positive")

        observation = np.array(
            [
                [1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
            ],
            dtype=np.float64,
        )
        noise = np.eye(2, dtype=np.float64) * variance
        innovation = np.array(measurement_enu, dtype=np.float64) - observation @ self._state
        innovation_cov = observation @ self._cov @ observation.T + noise
        gain = self._cov @ observation.T @ np.linalg.inv(innovation_cov)
        self._state = self._state + gain @ innovation
        self._cov = (_identity4() - gain @ observation) @ self._cov
        return self.position_enu

    def step(
        self,
        dt_s: float,
        *,
        measurement_enu: Point2 | None = None,
        sigma_m: float | None = None,
    ) -> Point2:
        """Predict forward, optionally fuse a measurement, return the position."""
        self.predict(dt_s)
        if measurement_enu is not None:
            self.update(measurement_enu, sigma_m=sigma_m)
        return self.position_enu


def project_target(
    target_enu: Point2,
    drift_ms: Point2,
    duration_s: float,
) -> Point2:
    """Move a target along a constant drift for ``duration_s`` seconds."""
    if duration_s < 0.0:
        raise ValueError("duration_s cannot be negative")
    return (
        target_enu[0] + drift_ms[0] * duration_s,
        target_enu[1] + drift_ms[1] * duration_s,
    )


def point_inside_geofence(point: Point2, geofence: GeofenceConfig | None) -> bool:
    """Convenience wrapper used by the feasibility and allocator modules."""
    return _inside_geofence(point, geofence)
